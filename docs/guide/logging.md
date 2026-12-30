# Logging

Patera logs with [Loguru](https://loguru.readthedocs.io). Use `self.app.logger` in controllers
and services (or `app.logger`).

```python
self.app.logger.info("Note created")
self.app.logger.bind(note_id=note.id).warning("Note title truncated")
```

## The default sink

The default console sink is configured with `DEFAULT_LOGGER`, a `DefaultLoggerConfig` model.
Fields you leave out keep their defaults, and unknown fields are rejected:

```python
from patera.logging import DefaultLoggerConfig


class Config(BaseConfig):
    ...
    DEFAULT_LOGGER: DefaultLoggerConfig = DefaultLoggerConfig(
        SINK="STDERR",             # STDERR, STDOUT, NULL or a file path
        LEVEL="INFO",
        COLORIZE=True,
    )
```

Fields can also be set from the environment, for example `PATERA_DEFAULT_LOGGER__LEVEL=INFO`.
`ENQUEUE`, which formats and writes records in a background thread, is on by default, except on
Android and iOS. Records that wait for the console or a file are written together. Each server worker has its own thread. In a process forked after the application was created,
such as a worker of `gunicorn --preload`, records are written without one. When 10,000 records wait
for a sink that is too slow, logging waits until there is room.

Patera logs each HTTP request once, when its response is sent. `patera dev` and `patera prod` keep the
request log of the server off, so requests do not appear twice. When you start another server yourself,
turn its request log off too, as with Uvicorn's
[`--no-access-log`](../getting-started/running.md#other-asgi-servers). To see Uvicorn's request log during
development as well, set `PATERA_ACCESS_LOG=true` for `patera dev`.

## Log files

Every record at `LOG_FILES.LEVEL` or above is also written to a JSON Lines file, one JSON object
per line with `time`, `level`, `message`, `logger_name`, `name`, `file`, `line`, `function`,
`process`, `thread`, and, when present, `exception` (the formatted traceback) and `extra` (values
bound with `logger.bind(...)`). The [admin dashboard](../extensions/admin.md) reads its log view
from these files.

```python
from patera.logging import LogFilesConfig


class Config(BaseConfig):
    ...
    LOG_FILES: LogFilesConfig = LogFilesConfig(
        PATH="logs/patera.jsonl",  # relative to the application package; must end with .jsonl
        LEVEL="INFO",
        ROTATION="10 MB",          # size, time of day ("00:00") or interval ("1 day"); None = never
        FILE_COUNT=5,              # files kept, including the active one
    )
```

| Field | Default | Description |
|-------|---------|-------------|
| `ENABLED` | `True` | Write log files. |
| `PATH` | `logs/patera.jsonl` | Active file. Rotated files are renamed with their rotation time, e.g. `patera.2026-10-09_13-25-00_123456.jsonl`. |
| `LEVEL` | `DEBUG` | Minimum level written. |
| `ROTATION` | `10 MB` | When the active file is rotated. |
| `FILE_COUNT` | `5` | Number of files kept; older rotated files are deleted. |
| `ENQUEUE` | `True`; `False` on Android and iOS | Write from a background thread, so a request does not wait for the disk. |
| `READ_LIMIT` | `10000` | Maximum number of newest records returned by `app.log_files.read()`. |

`app.log_files.read(limit)` (or `await app.log_files.read_async(limit)`) returns the newest
records, oldest first.

!!! note "Several workers"

    Server workers on one machine can share a log file, also with `ROTATION`: a lock file next to it
    (`logs/.patera.jsonl.lock`) keeps the others from writing while one rotates. The same applies to
    custom loggers with a file sink and `ROTATION`. Leave the lock file in place. On network file
    systems without locks, and for containers or machines that share a folder without them, give
    each its own `PATH`.

## Custom sinks

Additional sinks are classes in a `logging` / `loggers` folder:

```python
# app/loggers/file_logger.py
from patera.logging import LoggerBase, logger


@logger("File logger")
class FileLogger(LoggerBase):
    def get_filter(self):
        return lambda record: record["level"].no >= 30   # WARNING and above
```

Its settings are read from the config field named after the class:

```python
class Config(BaseConfig):
    ...
    FILE_LOGGER: dict[str, Any] = {
        "SINK": "logs/app.log",     # relative to the application package
        "LEVEL": "WARNING",
        "ROTATION": "5 MB",
        "RETENTION": "10 days",
        "COMPRESSION": "zip",
    }
```

Override the sink getters as needed; `configs_model` selects the settings model. Loguru is
process-global, so applications in the same process share its sinks.

!!! note

    Each HTTP request is logged once, with its status code, when the response is sent.
    Built-in request logging includes the query string. Redact at the logging boundary or avoid
    sensitive URL parameters.

With the [telemetry](../extensions/telemetry.md) extension, the log records of a request also
carry `trace_id` and `span_id`, which link them to the request's trace.

## Request observers

For HTTP metrics, register an observer, typically from an extension listed in `app_extensions`:

```python
from typing import TYPE_CHECKING

from patera import BaseExtension, RequestRecord

if TYPE_CHECKING:
    from app import App


class RequestMetrics(BaseExtension["App"]):
    def init(self):
        self.app.add_request_observer(self.observe)

    def observe(self, record: RequestRecord):
        if record.duration > 1:
            self.app.logger.warning(f"Slow request: {record.method} {record.path}")
```

- Observers see static requests and routing failures that middleware misses, and run after the
  response is sent.
- Records include the method, path, matched route (or `None`), sent status, start time and
  duration in seconds.
- Keep callbacks quick. Failures are logged and skipped, and an observer cannot change the response.
