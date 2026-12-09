"""
Reporting of configuration errors that stop the application from starting.

Servers print such an error as one line among the log output, and the log
itself is written through a queue, so the error can appear before log lines
that were emitted earlier. The report flushes the log first and then prints
a framed block to standard error, with a hint when the development server is
waiting for a change to reload.
"""

from __future__ import annotations

import os
import sys
from typing import TextIO

#: Set by ``patera dev``: the server reloads when a file changes.
DEV_SERVER_ENV = "PATERA_DEV_SERVER"

_RED = "\x1b[1;31m"
_RESET = "\x1b[0m"


def report_startup_error(exc: BaseException, stream: TextIO | None = None) -> None:
    """Prints ``exc`` as a framed block on standard error (or ``stream``)."""
    stream = stream or sys.stderr
    try:
        from loguru import logger

        logger.complete()  # write queued log lines first, in order
    except Exception:  # pragma: no cover - reporting must never fail
        pass

    lines = ["Patera could not start", ""]
    lines += str(exc).splitlines() or [type(exc).__name__]
    if os.environ.get(DEV_SERVER_ENV) == "1":
        lines += [
            "",
            "The development server is waiting: fix the configuration and save",
            "a file, and it reloads.",
        ]
    rule = "=" * min(max(len(line) for line in lines) + 4, 100)
    body = "\n".join(f"  {line}" if line else "" for line in lines)
    text = f"\n{rule}\n{body}\n{rule}\n"
    try:
        isatty = stream.isatty()
    except Exception:  # pragma: no cover
        isatty = False
    if isatty and not os.environ.get("NO_COLOR"):
        text = f"{_RED}{text}{_RESET}"
    try:
        stream.write(text + "\n")
        stream.flush()
    except Exception:  # pragma: no cover - reporting must never fail
        pass
