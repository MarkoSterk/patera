"""
The background queue of the log sinks (the ``ENQUEUE`` settings).

Loguru's own queue is a ``multiprocessing`` pipe: every record is pickled,
sent through the pipe and unpickled by a thread of the same process. Server
workers do not need that, because each worker creates its own application
with its own sinks. Here records are handed to that thread directly, which
costs a request much less.

That thread also does most of the work. A record usually waits as it is and is
formatted by the thread, and the records waiting for a file or the console are
written together, in batches. Writing them one by one would cost several system
calls each, and with every one of them the thread gives up the interpreter to
the application and has to wait for it again.

A process forked from one whose sinks already exist (``gunicorn --preload``,
``multiprocessing`` with the fork method) has a copy of the sinks, but not
their threads. Its records are written directly, without a queue.
"""

from __future__ import annotations

import os
import queue
import threading
import time
from functools import partial
from multiprocessing.context import BaseContext
from typing import Any, Callable, Optional
from weakref import WeakSet

from loguru import logger as loguru_logger
from loguru._handler import Handler, Message

#: Records that may wait for a sink. When a sink is slower than the
#: application for so long that this many wait, logging waits too, so a
#: stuck console cannot use up the memory.
MAX_WAITING_RECORDS = 10_000

#: Values of a record's "extra" that cannot change while the record waits.
_CONSTANT_TYPES = frozenset({str, int, float, bool, type(None)})

#: Returned instead of an item when there is none.
_NOTHING: Any = object()


def _message(text: str, record: Any) -> Any:
    """What Loguru gives a sink: a string with the record."""
    message: Any = Message(text)
    message.record = record
    return message


class Batch(Message):
    """The text of several records, for a sink to write in one piece."""

    #: The last of the records.
    record: Any
    _texts: list[str]
    _records: list[Any]

    @classmethod
    def of(cls, texts: list[str], records: list[Any]) -> Batch:
        batch = cls("".join(texts))
        batch._texts = texts
        batch._records = records
        batch.record = records[-1]
        return batch

    @property
    def messages(self) -> list[Any]:
        """One message for each record."""
        return list(map(_message, self._texts, self._records))


class _Unformatted:
    """A record that the background thread formats."""

    __slots__ = ("record", "level_id")

    def __init__(self, record: dict[str, Any], level_id: Any) -> None:
        self.record = record
        self.level_id = level_id


class _ThreadQueue:
    """The part of ``multiprocessing.SimpleQueue`` that Loguru uses."""

    def __init__(self) -> None:
        self._queue: queue.SimpleQueue[Any] = queue.SimpleQueue()
        #: The text of an ``_Unformatted`` record, or None if that failed.
        self.format: Callable[[_Unformatted], Optional[str]]
        #: Characters in a batch; 0 passes every record on alone.
        self.batch_size = 0
        # A message taken from the queue that did not fit into the last batch,
        # or a signal that came after it.
        self._next: Any = _NOTHING

    def get(self) -> Any:
        """
        Waits for the next item: a message, a batch of all messages that wait,
        or one of Loguru's signals (None and True).
        """
        if self._next is not _NOTHING:
            item, self._next = self._next, _NOTHING
        else:
            item = self._queue.get()

        texts: list[str] = []
        records: list[Any] = []
        room = self.batch_size
        while True:
            if type(item) is _Unformatted:
                text, record = self.format(item), item.record
            elif item is None or item is True:
                if not texts:
                    return item
                self._next = item
                break
            else:
                text, record = item, item.record
            if text is not None:
                # A character the output cannot encode fails the whole write,
                # so only ASCII is batched. It also makes the length the
                # number of bytes.
                room = room - len(text) if text.isascii() else -1
                if room < 0 and texts:
                    self._next = _message(text, record)
                    break
                texts.append(text)
                records.append(record)
                if room <= 0:
                    break
            try:
                item = self._queue.get_nowait()
            except queue.Empty:
                if texts:
                    break
                item = self._queue.get()
        if len(texts) == 1:
            return _message(texts[0], records[0])
        return Batch.of(texts, records)

    def put(self, item: Any) -> None:
        # Several threads may get here at once and each add a record more.
        while self._queue.qsize() >= MAX_WAITING_RECORDS:
            time.sleep(0.001)
        self._queue.put(item)


class ThreadQueueContext(BaseContext):
    """A ``multiprocessing`` context for Loguru whose queue stays in the process."""

    def SimpleQueue(self) -> Any:
        return _ThreadQueue()

    def Event(self) -> Any:
        return threading.Event()

    def Lock(self) -> Any:
        return threading.Lock()


class _QueuedHandler(Handler):
    """
    A Loguru handler that leaves the formatting to its background thread.

    Only records that look the same a moment later are left to it. Everything
    else is formatted at once, by Loguru: tracebacks, which show the values of
    variables; ``extra`` values that can change or belong to a thread, such as
    a database model; and the rarely used ``opt(raw=True)`` and
    ``opt(colors=True)``.
    """

    #: Formats a record in place of the ``format`` option, which must give the
    #: same text.
    _patera_format_line: Optional[Callable[[dict[str, Any]], str]]

    def emit(
        self,
        record: dict[str, Any],
        level_id: Any,
        from_decorator: bool,
        is_raw: bool,
        colored_message: Any,
    ) -> None:
        if (
            not self._enqueue
            or is_raw
            or colored_message is not None
            or record["exception"] is not None
        ):
            super().emit(record, level_id, from_decorator, is_raw, colored_message)
            return
        try:
            if self._levelno > record["level"].no:
                return
            if self._filter is not None and not self._filter(record):
                return
            extra = record["extra"]
            for value in extra.values():
                if type(value) not in _CONSTANT_TYPES:
                    break
            else:
                # Copied, because the other sinks may add to the record.
                waiting = _Unformatted({**record, "extra": {**extra}}, level_id)
                # Without the lock of the sink: the queue needs none.
                if not self._stopped:
                    self._queue.put(waiting)
                return
        except Exception:
            if not self._error_interceptor.should_catch():
                raise
            self._error_interceptor.print(record)
            return
        super().emit(record, level_id, from_decorator, is_raw, colored_message)

    def _patera_format(self, item: _Unformatted) -> Optional[str]:
        """Formats a record as Loguru's emit() does; reports a failure like it."""
        record = item.record
        try:
            if self._patera_format_line is not None:
                return self._patera_format_line(record)
            template = (
                self._precolorized_formats[item.level_id]
                if self._colorize
                else self._decolorized_format
            )
            record["exception"] = ""  # what the format shows for None
            try:
                return template.format_map(record)
            finally:
                record["exception"] = None
        except Exception:
            self._error_interceptor.print(record)
            return None


_queued_handlers: WeakSet[Any] = WeakSet()


def add_queued_sink(
    sink: Any,
    *,
    batch_size: int = 0,
    format_line: Optional[Callable[[dict[str, Any]], str]] = None,
    **options: Any,
) -> int:
    """
    Adds ``sink`` to Loguru behind an in-process queue; returns its handler id.

    With ``batch_size``, up to that many characters of waiting records are
    written together. The sink then gets ``Batch`` messages. ``format_line``
    returns the same text as a ``format`` function, but only for records without
    an exception, and is called by the background thread.
    """
    sink_id = loguru_logger.add(
        sink, **{**options, "enqueue": True, "context": ThreadQueueContext()}
    )
    # Loguru has no public way to reach a handler.
    handler: Any = loguru_logger._core.handlers[sink_id]  # type: ignore[attr-defined]
    _queued_handlers.add(handler)
    handler._queue.batch_size = batch_size
    if (
        # A format function of the application may expect to run at once.
        (format_line is not None or not handler._is_formatter_dynamic)
        and not handler._serialize
        # With catch=False, a wrong format raises an error where it is logged.
        and handler._error_interceptor.should_catch()
    ):
        handler._patera_format_line = format_line
        # First, because other threads may be logging already.
        handler._queue.format = partial(_QueuedHandler._patera_format, handler)
        handler.__class__ = _QueuedHandler
    return sink_id


def _write_directly_after_fork() -> None:
    for handler in _queued_handlers:
        handler._enqueue = False


if hasattr(os, "register_at_fork"):  # not on Windows, which cannot fork
    os.register_at_fork(after_in_child=_write_directly_after_fork)
