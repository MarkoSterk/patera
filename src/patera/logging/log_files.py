"""
JSON Lines log files

Every log record is written as one JSON object per line. Files rotate by size
or time, and only a configured number of files is kept. The Admin dashboard
and other viewers read the most recent records back from these files.
"""

from __future__ import annotations

import asyncio
import glob
import json
import os
import traceback
from datetime import timedelta
from pathlib import Path
from typing import Any, Optional, Union

from loguru import logger as loguru_logger
from pydantic import BaseModel, ConfigDict, Field, field_validator

from .logger_config_base import LogLevel, add_sink, default_enqueue

#: Key of the record's "extra" dictionary that carries the serialized line.
_SERIALIZED_KEY = "_patera_jsonl"

# json.dumps() would create an encoder for every record.
_encode_json = json.JSONEncoder(ensure_ascii=False, default=str).encode


def _encode_text(value: Any) -> str:
    if type(value) is str:
        return json.encoder.encode_basestring(value)
    return _encode_json(value)  # no module name, or set by the application


RotationSetting = Union[int, timedelta, str]


class LogFilesConfig(BaseModel):
    """
    Configuration of the application's JSON Lines log files (``LOG_FILES``).
    """

    model_config = ConfigDict(extra="forbid")

    ENABLED: bool = Field(True, description="Write log records to JSON Lines files.")
    PATH: str = Field(
        "logs/patera.jsonl",
        description=(
            "Path of the active log file. A relative path is resolved from the "
            "application root. Must end with .jsonl."
        ),
    )
    LEVEL: LogLevel = Field(
        LogLevel.DEBUG, description="Minimum level of records written to the files."
    )
    ROTATION: Optional[RotationSetting] = Field(
        "10 MB",
        description=(
            "When the active file is rotated: a size ('10 MB' or a number of bytes), "
            "a time of day ('00:00'), or an interval ('1 day', '1 week'). "
            "None disables rotation."
        ),
    )
    FILE_COUNT: int = Field(
        5,
        ge=1,
        description=(
            "Number of files kept, including the active one. Older rotated "
            "files are deleted."
        ),
    )
    ENQUEUE: bool = Field(
        default_factory=default_enqueue,
        description="Write records from a background queue instead of the caller.",
    )
    READ_LIMIT: int = Field(
        10_000,
        ge=1,
        description="Maximum number of the newest records returned to readers.",
    )

    @field_validator("LEVEL", mode="before")
    @classmethod
    def normalize_level(cls, value: Any) -> Any:
        """Accepts case-insensitive level names from environment files."""
        if isinstance(value, str):
            return value.strip().upper()
        return value

    @field_validator("PATH")
    @classmethod
    def require_jsonl_suffix(cls, value: str) -> str:
        """Rotated files are recognised by the .jsonl suffix."""
        if Path(value).suffix.lower() != ".jsonl":
            raise ValueError("LOG_FILES.PATH must end with .jsonl")
        return value


def serialize_record(record: dict[str, Any], default_logger_name: str) -> str:
    """Returns one Loguru record as a single-line JSON object."""
    extra: dict[str, Any] = dict(record["extra"])
    extra.pop(_SERIALIZED_KEY, None)
    logger_name = extra.pop("logger_name", None) or default_logger_name

    # Takes a third less time than encoding a dictionary of these values.
    line = (
        f'{{"time": "{record["time"].isoformat()}"'
        f', "level": {_encode_text(record["level"].name)}'
        f', "message": {_encode_text(record["message"])}'
        f', "logger_name": {_encode_text(logger_name)}'
        f', "name": {_encode_text(record["name"])}'
        f', "file": {_encode_text(record["file"].name)}'
        f', "line": {record["line"]}'
        f', "function": {_encode_text(record["function"])}'
        f', "process": {record["process"].id}'
        f', "thread": {_encode_text(record["thread"].name)}'
    )

    exception = record["exception"]
    if exception is not None and exception.type is not None:
        text = "".join(
            traceback.format_exception(
                exception.type, exception.value, exception.traceback
            )
        ).rstrip()
        line += f', "exception": {_encode_text(text)}'

    if extra:
        line += f', "extra": {_encode_json(extra)}'

    return line + "}"


def _keep_newest(count: int):
    """
    Retention that keeps the ``count`` newest rotated files.

    Loguru's own count retention breaks modification-time ties by keeping the
    alphabetically first name, which is the oldest rotation. Linux records
    modification times with clock-tick granularity, so files rotated within
    one tick tie and the newest could be deleted. Rotated names carry the
    rotation time to the microsecond, so ties are broken by name instead,
    newest first, the same order :meth:`JsonLogFiles.files` uses.
    """

    def retention(logs: list[str]) -> None:
        ordered = sorted(
            logs, key=lambda log: (os.stat(log).st_mtime, log), reverse=True
        )
        for log in ordered[count:]:
            try:
                os.remove(log)
            except OSError:
                pass

    return retention


class JsonLogFiles:
    """
    Writes log records to rotating JSON Lines files and reads them back.

    The active file is ``PATH``. Rotated files sit next to it and carry the
    rotation time in their name, for example ``patera.2026-10-09_13-25-00_123456.jsonl``.
    """

    def __init__(
        self,
        config: LogFilesConfig,
        root_path: Union[str, Path],
        default_logger_name: str = "Patera Logger",
    ) -> None:
        self.config: LogFilesConfig = config
        path = Path(config.PATH)
        if not path.is_absolute():
            path = Path(root_path) / path
        self.path: Path = path
        self.default_logger_name: str = default_logger_name
        self._sink_id: Optional[int] = None

    @property
    def enabled(self) -> bool:
        return self.config.ENABLED

    @property
    def sink_id(self) -> Optional[int]:
        """Loguru handler id while the sink is attached."""
        return self._sink_id

    def _format(self, record: dict[str, Any]) -> str:
        record["extra"][_SERIALIZED_KEY] = serialize_record(
            record, self.default_logger_name
        )
        return "{extra[" + _SERIALIZED_KEY + "]}\n"

    def _format_line(self, record: dict[str, Any]) -> str:
        return serialize_record(record, self.default_logger_name) + "\n"

    def attach(self) -> Optional[int]:
        """Adds the file sink to Loguru. Returns the handler id, or None if disabled."""
        if not self.enabled:
            return None
        if self._sink_id is not None:
            return self._sink_id
        self.path.parent.mkdir(parents=True, exist_ok=True)
        options: dict[str, Any] = {
            "level": self.config.LEVEL.value,
            "format": self._format,
            "format_line": self._format_line,
            "enqueue": self.config.ENQUEUE,
            "backtrace": False,
            "diagnose": False,
            "colorize": False,
            "encoding": "utf-8",
            "mode": "a",
            "delay": True,
        }
        if self.config.ROTATION is not None:
            options["rotation"] = self.config.ROTATION
            # Keep that many rotated files next to the active one.
            options["retention"] = _keep_newest(self.config.FILE_COUNT - 1)
        self._sink_id = add_sink(self.path.as_posix(), **options)
        return self._sink_id

    def detach(self) -> None:
        """Removes the file sink from Loguru."""
        if self._sink_id is None:
            return
        try:
            loguru_logger.remove(self._sink_id)
        except ValueError:
            pass
        self._sink_id = None

    def files(self) -> list[Path]:
        """Existing log files, newest first; the active file comes first."""
        pattern = os.path.join(
            glob.escape(str(self.path.parent)),
            glob.escape(self.path.stem) + ".*" + glob.escape(self.path.suffix),
        )
        rotated: list[tuple[float, str, Path]] = []
        for path in map(Path, glob.glob(pattern)):
            if path == self.path:
                continue
            try:
                rotated.append((path.stat().st_mtime, path.name, path))
            except FileNotFoundError:  # just deleted by another worker
                continue
        rotated.sort(reverse=True)
        active = [self.path] if self.path.is_file() else []
        return active + [path for _, _, path in rotated]

    def read(self, limit: Optional[int] = None) -> list[dict[str, Any]]:
        """
        Returns the newest records, oldest first. At most ``limit`` records are
        returned; the default is ``READ_LIMIT``. Lines that are not complete
        JSON objects, such as a line still being written, are skipped.
        """
        limit = self.config.READ_LIMIT if limit is None else max(limit, 0)
        newest_first: list[dict[str, Any]] = []
        for path in self.files():
            if len(newest_first) >= limit:
                break
            try:
                lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
            except OSError:
                continue
            for line in reversed(lines):
                if len(newest_first) >= limit:
                    break
                line = line.strip()
                if not line:
                    continue
                try:
                    item = json.loads(line)
                except ValueError:
                    continue
                if isinstance(item, dict):
                    newest_first.append(item)
        newest_first.reverse()
        return newest_first

    async def read_async(self, limit: Optional[int] = None) -> list[dict[str, Any]]:
        """Same as read(), but runs the file access in a worker thread."""
        return await asyncio.to_thread(self.read, limit)
