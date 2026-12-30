"""
Log files that several processes write and rotate together.

Every server worker writes to the same log file. Loguru rotates it without
regard to the others: two workers can rename the file at the same moment,
which loses records, and a worker goes on writing to a file another one has
renamed, then rotates the new file far too early.

Here every write holds a lock on a file next to the log file
(``.patera.jsonl.lock`` for ``patera.jsonl``). Under the lock, a worker first
switches to the new file if another one has rotated, and only then decides
whether to rotate itself. Workers share the lock for ordinary records, which
the operating system appends in one piece, so they do not wait for each other;
the one that rotates, or writes several records at once, has it alone. The operating system releases the lock of a
process that dies.
"""

from __future__ import annotations

import os
import re
import sys
import time
from contextlib import contextmanager
from typing import Any, Iterator, Optional

from loguru._file_sink import FileSink

from .thread_queue import Batch

# Chosen once, at import. mypy understands sys.platform and checks only the
# running system's branch.
if sys.platform == "win32":
    import msvcrt

    def _lock(fd: int, shared: bool) -> bool:
        while True:
            try:
                os.lseek(fd, 0, os.SEEK_SET)
                msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
                return True
            except OSError:  # held by another process
                time.sleep(0.002)

    def _unlock(fd: int) -> None:
        os.lseek(fd, 0, os.SEEK_SET)
        msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)

else:
    import fcntl

    def _lock(fd: int, shared: bool) -> bool:
        try:
            fcntl.flock(fd, fcntl.LOCK_SH if shared else fcntl.LOCK_EX)
        except OSError:
            # Some network file systems have no locks. Writing without
            # one is better than not logging.
            return False
        return True

    def _unlock(fd: int) -> None:
        fcntl.flock(fd, fcntl.LOCK_UN)


#: Windows cannot rename a file while any process has it open, so there the
#: log file is open only during a write.
CLOSE_AFTER_WRITE = os.name == "nt"

#: Python writes longer records (more than 8 KiB encoded) in several pieces,
#: so another worker's record could end up in the middle of one.
LONG_RECORD = 2000


class ProcessLock:
    """A lock between processes (and between instances), held on a file."""

    def __init__(self, path: str) -> None:
        self.path = path
        self._fd: Optional[int] = None
        self._pid: Optional[int] = None

    def _open(self) -> int:
        # A forked process must open the file itself: it would share the lock
        # of an inherited descriptor with its parent.
        if self._fd is None or self._pid != os.getpid():
            if self._fd is not None:
                os.close(self._fd)
                self._fd = None
            os.makedirs(os.path.dirname(self.path), exist_ok=True)
            self._fd = os.open(self.path, os.O_RDWR | os.O_CREAT, 0o666)
            self._pid = os.getpid()
        return self._fd

    @contextmanager
    def hold(self, *, shared: bool = False) -> Iterator[None]:
        """
        Holds the lock, alone or together with others that ask for it with
        ``shared``. Windows has no shared locks here: it is always exclusive.
        """
        fd = self._open()
        locked = _lock(fd, shared)
        try:
            yield
        finally:
            if locked:
                _unlock(fd)

    def close(self) -> None:
        if self._fd is not None:
            os.close(self._fd)
            self._fd = None


class SharedFileSink(FileSink):
    """Loguru's file sink, with writes and rotation under a ``ProcessLock``."""

    def __init__(self, path: str, *, rotation: Any, **options: Any) -> None:
        self._rotation = rotation
        self._rotation_failed = False
        folder, name = os.path.split(os.path.abspath(path))
        # The leading dot keeps the lock file out of Loguru's retention, which
        # deletes files named like the log file.
        lock_name = f".{re.sub(r'[^\w.-]', '_', name)}.lock"
        self._process_lock = ProcessLock(os.path.join(folder, lock_name))
        #: Shown by Loguru as the name of the sink.
        self.name = repr(str(path))
        options["watch"] = True  # notice files replaced by another process
        if CLOSE_AFTER_WRITE and not options.get("delay"):
            # Loguru opens the file here. Left open until this worker's first
            # record, it would keep the other workers from rotating.
            with self._process_lock.hold():
                super().__init__(path, rotation=rotation, **options)
                self._close_file()
        else:
            super().__init__(path, rotation=rotation, **options)

    def write(self, message: Any) -> None:
        if (
            CLOSE_AFTER_WRITE
            or len(message) > LONG_RECORD
            or isinstance(message, Batch)
        ):
            self._write_alone(message)
            return

        with self._process_lock.hold(shared=True):
            if self._file is None:
                path = self._create_path()
                self._create_dirs(path)
                self._create_file(path)
            self._reopen_if_needed()
            if not self._rotation_function(message, self._file):
                self._file.write(message)
                return
            due = self._file

        with self._process_lock.hold():
            # Another worker may have rotated the file in between.
            self._reopen_if_needed()
            if self._file is due:
                self._terminate_file(is_rotating=True)
                self._file.write(message)
            else:
                super().write(message)

    def _write_alone(self, message: Any) -> None:
        with self._process_lock.hold():
            try:
                if isinstance(message, Batch) and self._is_due(message):
                    # Rotate between the same records as without a batch.
                    for single in message.messages:
                        super().write(single)
                else:
                    super().write(message)
            finally:
                if CLOSE_AFTER_WRITE and self._file is not None:
                    self._close_file()

    def _is_due(self, batch: Batch) -> bool:
        """Whether the file has to be rotated before the end of ``batch``."""
        if self._file is None:
            return True  # rare, and always so with CLOSE_AFTER_WRITE
        self._reopen_if_needed()
        if not self._rotation_function(batch, self._file):
            return False
        # Time-based rotation is due only once; ask again for each record.
        self._rotation_function = self._make_rotation_function(self._rotation)
        return True

    def stop(self) -> None:
        with self._process_lock.hold():
            super().stop()
        self._process_lock.close()

    def _create_file(self, path: str) -> None:
        super()._create_file(path)
        # MODE "w" empties the file at the start, not whenever it is reopened.
        self._kwargs["mode"] = self._kwargs["mode"].replace("w", "a")
        # Time-based rotation remembers when the file is due. Another process
        # may have started this one, so that is worked out again.
        self._rotation_function = self._make_rotation_function(self._rotation)

    def _terminate_file(self, *, is_rotating: bool = False) -> None:
        if not is_rotating:
            super()._terminate_file(is_rotating=False)
            return
        try:
            super()._terminate_file(is_rotating=True)
            self._rotation_failed = False
        except OSError as exc:
            # Another program has the file open (Windows), for example. Keep
            # logging to it; the next record tries again.
            if self._file is None:
                self._create_file(self._create_path())
            if not self._rotation_failed:
                self._rotation_failed = True
                self._report(exc)

    def _report(self, exc: OSError) -> None:
        if sys.stderr is not None:
            print(
                f"Patera could not rotate the log file {self.name}; it keeps "
                f"writing to it and tries again: {exc}",
                file=sys.stderr,
            )
