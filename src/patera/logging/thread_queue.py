"""
The background queue of the log sinks (the ``ENQUEUE`` settings).

Loguru's own queue is a ``multiprocessing`` pipe: every record is pickled,
sent through the pipe and unpickled by a thread of the same process. Server
workers do not need that, because each worker creates its own application
with its own sinks. Here records are handed to that thread directly, which
costs a request much less.

A process forked from one whose sinks already exist (``gunicorn --preload``,
``multiprocessing`` with the fork method) has a copy of the sinks, but not
their threads. Its records are written directly, without a queue.
"""

from __future__ import annotations

import os
import queue
import threading
import time
from multiprocessing.context import BaseContext
from typing import Any
from weakref import WeakSet

from loguru import logger as loguru_logger

#: Records that may wait for a sink. When a sink is slower than the
#: application for so long that this many wait, logging waits too, so a
#: stuck console cannot use up the memory.
MAX_WAITING_RECORDS = 10_000


class _ThreadQueue:
    """The part of ``multiprocessing.SimpleQueue`` that Loguru uses."""

    def __init__(self) -> None:
        self._queue: queue.SimpleQueue[Any] = queue.SimpleQueue()
        self.get = self._queue.get

    def put(self, item: Any) -> None:
        # Loguru calls put() under the lock of the sink, so one thread at a
        # time gets here and the limit holds.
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


_queued_handlers: WeakSet[Any] = WeakSet()


def add_queued_sink(sink: Any, **options: Any) -> int:
    """Adds ``sink`` to Loguru behind an in-process queue; returns its handler id."""
    sink_id = loguru_logger.add(
        sink, **{**options, "enqueue": True, "context": ThreadQueueContext()}
    )
    # Loguru has no public way to reach a handler.
    _queued_handlers.add(loguru_logger._core.handlers[sink_id])  # type: ignore[attr-defined]
    return sink_id


def _write_directly_after_fork() -> None:
    for handler in _queued_handlers:
        handler._enqueue = False


if hasattr(os, "register_at_fork"):  # not on Windows, which cannot fork
    os.register_at_fork(after_in_child=_write_directly_after_fork)
