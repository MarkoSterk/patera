"""
Base logger configuration class
"""

import codecs
import os
import select
import sys
from abc import ABC
from datetime import timedelta
from pathlib import Path
from typing import (
    Dict,
    Any,
    Generic,
    TypeVar,
    Union,
    Optional,
    ClassVar,
    cast,
    TYPE_CHECKING,
    IO,
    Callable,
    Protocol,
    runtime_checkable,
    Type,
)
from enum import StrEnum
from pydantic import BaseModel, field_validator, Field, ConfigDict

from loguru import logger as logoru_logger

from ..utilities import pascal_to_upper_snake
from .shared_file import SharedFileSink
from .thread_queue import add_queued_sink

if TYPE_CHECKING:
    from ..patera import Patera


@runtime_checkable
# pylint: disable=R0903
class Writable(Protocol):
    def write(self, s: str) -> Any: ...


SinkInput = Union[str, Path, IO[str], IO[bytes], Callable[[str], Any], Writable]
SinkAccepted = Union[str, Writable, Callable[[str], None]]
RotationType = Union[str, int, timedelta, Callable[[str, Any], Any]]
RetentionType = Union[str, int, timedelta, Callable[[str, Any], Any]]
CompressionType = Optional[str]
FilterType = Union[None, str, Dict[str, str], Callable[[Dict[str, Any]], bool]]


class OutputSink(StrEnum):
    STDERR = "STDERR"
    STDOUT = "STDOUT"


class LogLevel(StrEnum):
    TRACE = "TRACE"
    DEBUG = "DEBUG"
    INFO = "INFO"
    WARNING = "WARNING"
    ERROR = "ERROR"
    CRITICAL = "CRITICAL"


def default_enqueue() -> bool:
    """
    Default of the ``ENQUEUE`` settings: on, except on phones, where an
    application serves one user and needs no writer threads.
    """
    return sys.platform not in ("android", "ios")


#: Options of Loguru's file sinks, which other sinks do not accept.
_FILE_OPTIONS = {
    "rotation",
    "retention",
    "compression",
    "mode",
    "delay",
    "encoding",
    "buffering",
    "watch",
}


#: Python writes up to 8 KiB to a file in one piece, which keeps the records of
#: several processes apart. Windows adds a character to each line.
_FILE_BATCH = 7_500

#: The same for a console that is a pipe, as in a container.
_CONSOLE_BATCH = getattr(select, "PIPE_BUF", 4096)


def _batch_size(sink: Any, options: dict[str, Any]) -> int:
    """
    How many characters may be written to ``sink`` at once; 0 for one record at
    a time, which sinks and rotation functions of the application expect.
    """
    if isinstance(sink, str):
        if callable(options.get("rotation")):
            return 0
        encoding = options.get("encoding", "utf-8")
        is_utf8 = encoding is not None and codecs.lookup(encoding).name == "utf-8"
        return _FILE_BATCH if is_utf8 else 0
    return _CONSOLE_BATCH if sink is sys.stderr or sink is sys.stdout else 0


def add_sink(
    sink: Any,
    *,
    format_line: Optional[Callable[[dict[str, Any]], str]] = None,
    **options: Any,
) -> int:
    """
    Adds ``sink`` to Loguru and returns its handler id. With ``enqueue`` its
    records are written by a background thread (see ``thread_queue``). A file
    with ``rotation`` can be shared by several processes (see ``shared_file``).
    ``format_line`` is explained at ``add_queued_sink``.
    """
    batch_size = _batch_size(sink, options) if options.get("enqueue") else 0
    if (
        isinstance(sink, str)
        and options.get("rotation") is not None
        and sink.lower() != os.devnull.lower()
    ):
        file_options = {
            name: options.pop(name) for name in _FILE_OPTIONS & options.keys()
        }
        options.setdefault("colorize", False)
        sink = SharedFileSink(sink, **file_options)
    if options.get("enqueue"):
        return add_queued_sink(
            sink, batch_size=batch_size, format_line=format_line, **options
        )
    return logoru_logger.add(sink, **options)


class LoggerConfigBase(BaseModel):
    """
    Base config model for loggers
    """

    model_config = ConfigDict(extra="allow")

    SINK: Optional[str | Path] = Field(
        OutputSink.STDERR.value, description="Output of the logger"
    )
    LEVEL: Optional[LogLevel] = Field(
        LogLevel.TRACE, description="Log level for logger implementation"
    )
    FORMAT: Optional[str] = Field(
        "<green>{time:HH:mm:ss}</green> | <level>{level}</level> | {extra[logger_name]} | <level>{message}</level>",
        description="Output format",
    )
    ENQUEUE: Optional[bool] = Field(
        False,
        description="Use enqueue or not. For thread, process and coroutine safe logging.",
    )
    BACKTRACE: Optional[bool] = Field(True, description="Use backtrace")
    DIAGNOSE: Optional[bool] = Field(True, description="Diagnose mode")
    COLORIZE: Optional[bool] = Field(True, description="Colorize output")
    DELAY: Optional[bool] = Field(True, description="Use delay")
    ROTATION: Optional[RotationType] = Field(
        "5 MB", description="Size of log file before rotating."
    )
    RETENTION: Optional[RetentionType] = Field(
        "10 days", description="How long log files are kept before automatic erasure."
    )
    COMPRESSION: CompressionType = Field(
        "zip", description="If log files should be compressed. No compression = None"
    )
    SERIALIZE: Optional[bool] = Field(False)
    ENCODING: Optional[str] = Field(
        "utf-8", description="Encoding of logged messages - for file logging."
    )
    MODE: Optional[str] = Field(
        "a", description="If log messages should be appended to the file."
    )

    @field_validator("SINK", mode="before")
    @classmethod
    def normalize_sink(cls, v):
        """Accept case-insensitive sink aliases and convert to canonical form."""
        if v is None:
            return v
        if isinstance(v, Path):
            return v
        if not isinstance(v, str):
            raise TypeError("SINK must be a string, pathlib.Path, or None.")

        s = v.strip().upper()
        if s in {"STDERR", "SYS.ERR", "CONSOLE", "ERR"}:
            return "STDERR"
        if s in {"STDOUT", "SYS.OUT", "OUT"}:
            return "STDOUT"
        if s in {"NULL", "DEVNULL", "NONE"}:
            return "NULL"

        # Otherwise treat it as a filesystem path
        return Path(v)

    @field_validator("LEVEL", mode="before")
    @classmethod
    def normalize_level(cls, v):
        """Accept enum instances or case-insensitive strings from .env files."""
        if v is None or isinstance(v, LogLevel):
            return v
        if not isinstance(v, str):
            raise TypeError("LEVEL must be a LogLevel, string, or None.")

        value = v.strip().upper()
        try:
            return LogLevel(value)
        except ValueError as exc:
            allowed = ", ".join(level.value for level in LogLevel)
            raise ValueError(
                f"Invalid log level '{v}'. Allowed values: {allowed}"
            ) from exc


class DefaultLoggerConfig(LoggerConfigBase):
    """
    Configuration of Patera's default console logger (``DEFAULT_LOGGER``).

    Unknown keys are rejected, so a misspelt setting fails at startup.
    """

    model_config = ConfigDict(extra="forbid")

    SINK: Optional[str | Path] = Field(
        OutputSink.STDERR.value,
        description="STDERR, STDOUT, NULL, or a file path relative to the application root",
    )
    LEVEL: Optional[LogLevel] = Field(LogLevel.TRACE, description="Minimum log level")
    FORMAT: Optional[str] = Field(
        (
            "<green>{time:HH:mm:ss}</green> | "
            "<level>{level}</level> | "
            "{extra[logger_name]} | "
            "<level>{message}</level>"
        ),
        description="Loguru format string",
    )
    ROTATION: Optional[RotationType] = Field(
        None, description="Rotation of a file sink. None disables rotation."
    )
    RETENTION: Optional[RetentionType] = Field(
        None, description="Retention of rotated files of a file sink."
    )
    COMPRESSION: CompressionType = Field(
        None, description="Compression of rotated files of a file sink."
    )
    ENQUEUE: Optional[bool] = Field(
        default_factory=default_enqueue,
        description="Write records from a background queue.",
    )
    BACKTRACE: Optional[bool] = Field(True, description="Extend exception tracebacks")
    DIAGNOSE: Optional[bool] = Field(
        True, description="Show variable values in exception tracebacks"
    )
    COLORIZE: Optional[bool] = Field(True, description="Colorize output")
    SERIALIZE: Optional[bool] = Field(
        False, description="Write Loguru's JSON serialization instead of FORMAT"
    )
    ENCODING: Optional[str] = Field("utf-8", description="Encoding of a file sink")
    MODE: Optional[str] = Field("a", description="Open mode of a file sink")
    DELAY: Optional[bool] = Field(
        True, description="Create a file sink on the first record"
    )


AppT = TypeVar("AppT", bound="Patera", default="Patera")


def logger(name: Optional[str] = None):

    def decorator(logger_cls: Type[LoggerBase]) -> Type[LoggerBase]:
        setattr(logger_cls, "_logger_name", name)
        setattr(logger_cls, "_logger", True)
        return logger_cls

    return decorator


class LoggerBase(ABC, Generic[AppT]):
    """
    Base template for configuring a Loguru sink.

    Settings are read from the configuration field named after the class in
    upper snake case (AuditLogger -> AUDIT_LOGGER). Subclasses override
    get_sink() or the other getters to change how the sink is set up.
    """

    configs_model: ClassVar[Optional[Type[LoggerConfigBase]]] = cast(
        Type[LoggerConfigBase], None
    )

    def __init__(self, app: AppT):
        self._app: AppT = app
        # loads configs for the logger from application configurations
        # by the config class name as upper-case
        # example: CustomLoggerConfig -> CUSTOM_LOGGER_CONFIG
        conf: Any = app.get_conf(self.configs_name, {}) or {}
        if isinstance(conf, BaseModel):
            conf = conf.model_dump()
        self.conf: Dict[str, Any] = self.validate_configs(conf)

    def validate_configs(self, configs: dict[str, Any]) -> dict[str, Any]:
        """Validates the logger's settings with configs_model (LoggerConfigBase by default)."""
        model = self.configs_model or LoggerConfigBase
        return model.model_validate(configs).model_dump()

    @property
    def app(self) -> AppT:
        return self._app

    @property
    def configs_name(self) -> str:
        """Returns class name as upper snake case (HTTPLogger -> HTTP_LOGGER)"""
        return pascal_to_upper_snake(self.__class__.__name__)

    def get_sink(self) -> SinkInput:
        sink = self.conf.get("SINK", "STDERR")
        if sink == "STDERR":
            return sys.stderr
        if sink == "STDOUT":
            return sys.stdout
        if sink == "NULL":
            return "NUL" if sys.platform.startswith("win") else "/dev/null"

        sink_p = Path(sink)
        if sink_p.is_absolute():
            sink_p.mkdir(parents=True, exist_ok=True)
            return sink_p
        sink = str(sink).lstrip("\\/")
        p = Path(self.app.root_path) / sink
        p.parent.mkdir(parents=True, exist_ok=True)
        return p

    def get_conf_value(self, key: str, default: Any = None) -> Any:
        return self.conf.get(key, default)

    def get_level(self) -> Union[str, int]:
        return self.get_conf_value("LEVEL", LogLevel.INFO)

    def get_format(self) -> str:
        # includes the logger name as a constant-like tag
        return self.get_conf_value(
            "FORMAT",
            "<green>{time:YYYY-MM-DD HH:mm:ss.SSS}</green> | "
            "<level>{level: <8}</level> | {extra[logger_name]} | "
            "{name}:{function}:{line} - <cyan>{message}</cyan>",
        )

    def get_rotation(self) -> Optional[RotationType]:
        return self.get_conf_value("ROTATION", None)

    def get_retention(self) -> Optional[RetentionType]:
        return self.get_conf_value("RETENTION", None)

    def get_compression(self) -> CompressionType:
        return self.get_conf_value("COMPRESSION", None)

    def get_filter(self) -> FilterType:
        return None

    def _wrap_filter_with_logger_name(
        self, original_filter: FilterType
    ) -> Callable[[Dict[str, Any]], bool]:
        def _wrapped(record: Dict[str, Any]) -> bool:
            # Injects the logger name as extra information
            record["extra"].setdefault("logger_name", self.logger_name)

            if original_filter is None:
                return True
            if callable(original_filter):
                return bool(original_filter(record))
            if isinstance(original_filter, str):
                return record.get("name") == original_filter
            if isinstance(original_filter, dict):
                return all(
                    record["extra"].get(k) == v for k, v in original_filter.items()
                )
            return True

        return _wrapped

    def get_enqueue(self) -> bool:
        return self.get_conf_value("ENQUEUE", default_enqueue())

    def get_backtrace(self) -> bool:
        return self.get_conf_value("BACKTRACE", False)

    def get_diagnose(self) -> bool:
        return self.get_conf_value("DIAGNOSE", False)

    def get_colorize(self) -> Optional[bool]:
        return self.get_conf_value("COLORIZE", None)

    def get_serialize(self) -> bool:
        return self.get_conf_value("SERIALIZE", False)

    def get_encoding(self) -> Optional[str]:
        return self.get_conf_value("ENCODING", "utf-8")

    def get_mode(self) -> Optional[str]:
        return self.get_conf_value("MODE", "a")

    def get_delay(self) -> bool:
        return self.get_conf_value("DELAY", True)

    def _build_handler_kwargs(self) -> Dict[str, Any]:
        return {
            "level": self.get_level(),
            "format": self.get_format(),
            "rotation": self.get_rotation(),
            "retention": self.get_retention(),
            "compression": self.get_compression(),
            "filter": self.get_filter(),
            "enqueue": self.get_enqueue(),
            "backtrace": self.get_backtrace(),
            "diagnose": self.get_diagnose(),
            "colorize": self.get_colorize(),
            "serialize": self.get_serialize(),
            "encoding": self.get_encoding(),
            "mode": self.get_mode(),
            "delay": self.get_delay(),
        }

    def _is_path_sink(self, sink: SinkAccepted) -> bool:
        return isinstance(sink, str)

    def _is_stream_sink(self, sink: SinkAccepted) -> bool:
        return (not isinstance(sink, str)) and hasattr(sink, "write")

    def _normalize_sink(self, sink: SinkInput) -> SinkAccepted:
        if isinstance(sink, Path):
            return sink.as_posix()
        return sink  # type: ignore[return-value]

    def _filter_kwargs_for_sink(
        self, sink: SinkAccepted, kwargs: Dict[str, Any]
    ) -> Dict[str, Any]:
        # Common kwargs accepted by all sinks
        common = {
            "level",
            "format",
            "filter",
            "colorize",
            "serialize",
            "backtrace",
            "diagnose",
            "enqueue",
            "catch",
        }
        # File-path only kwargs (Loguru opens the file for you)
        file_only = {
            "rotation",
            "retention",
            "compression",
            "mode",
            "delay",
            "encoding",
            "buffering",
        }
        # Streams (TextIO / Writable): no rotation/retention/compression/encoding/mode/delay
        stream_only: set = set()  # (no extra)
        # Callables: also no file-only kwargs
        callable_only: set = set()

        if self._is_path_sink(sink):
            allowed = common | file_only
        elif self._is_stream_sink(sink):
            allowed = common | stream_only
        else:  # callable sink
            allowed = common | callable_only

        return {k: v for k, v in kwargs.items() if k in allowed and v is not None}

    def configure(self) -> int:

        raw_sink = self.get_sink()
        sink = self._normalize_sink(raw_sink)

        base_kwargs = self._build_handler_kwargs()
        # Wrap filter to inject extra["logger_name"] for every record to this sink
        base_kwargs["filter"] = self._wrap_filter_with_logger_name(
            base_kwargs.get("filter")
        )

        kwargs = self._filter_kwargs_for_sink(sink, base_kwargs)
        logger_sink_id: int = add_sink(sink, **kwargs)

        return logger_sink_id

    @property
    def logger_name(self) -> str:
        return getattr(self, "_logger_name", None) or self.__class__.__name__
