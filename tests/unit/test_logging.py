"""
Default logger configuration model and the JSON Lines log files.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest
from pydantic import ValidationError

from patera import BaseConfig
from patera.logger import DefaultLogger
from patera.logging import DefaultLoggerConfig, JsonLogFiles, LogFilesConfig
from patera.logging.logger_config_base import add_sink


def _lines(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text("utf-8").splitlines()]


def test_default_logger_is_a_pydantic_model():
    configs = BaseConfig(BASE_PATH=".")
    assert isinstance(configs.DEFAULT_LOGGER, DefaultLoggerConfig)
    assert configs.DEFAULT_LOGGER.LEVEL == "TRACE"
    assert configs.DEFAULT_LOGGER.ROTATION is None
    assert isinstance(configs.LOG_FILES, LogFilesConfig)
    assert configs.LOG_FILES.PATH == "logs/patera.jsonl"


def test_logger_settings_from_nested_environment_variables(monkeypatch):
    monkeypatch.setenv("PATERA_DEFAULT_LOGGER__LEVEL", "warning")
    monkeypatch.setenv("PATERA_LOG_FILES__FILE_COUNT", "3")
    monkeypatch.setenv("PATERA_LOG_FILES__ROTATION", "1 MB")
    configs = BaseConfig(BASE_PATH=".")
    assert configs.DEFAULT_LOGGER.LEVEL == "WARNING"
    assert configs.LOG_FILES.FILE_COUNT == 3
    assert configs.LOG_FILES.ROTATION == "1 MB"


def test_logger_models_reject_unknown_keys_and_bad_values():
    with pytest.raises(ValidationError):
        DefaultLoggerConfig(LEVL="INFO")  # type: ignore[call-arg]
    with pytest.raises(ValidationError):
        LogFilesConfig(PATH="logs/app.log")
    with pytest.raises(ValidationError):
        LogFilesConfig(FILE_COUNT=0)


def test_dictionary_override_uses_default_logger_defaults(make_app):
    app = make_app(DEFAULT_LOGGER={"LEVEL": "ERROR", "ENQUEUE": False})
    conf = DefaultLogger(app).conf
    assert conf["LEVEL"] == "ERROR"
    assert conf["ROTATION"] is None  # DefaultLoggerConfig default, not LoggerConfigBase
    assert conf["COLORIZE"] is True


@pytest.mark.parametrize(
    ("platform", "expected"),
    [("android", False), ("ios", False), ("linux", True), ("win32", True)],
)
def test_enqueue_is_off_by_default_only_on_phones(monkeypatch, platform, expected):
    class Config(BaseConfig):
        BASE_PATH: str = "."

    monkeypatch.setattr(sys, "platform", platform)
    configs = Config()
    assert configs.DEFAULT_LOGGER.ENQUEUE is expected
    assert configs.LOG_FILES.ENQUEUE is expected


@pytest.mark.parametrize(
    ("platform", "value"), [("android", True), ("ios", True), ("linux", False)]
)
def test_explicit_enqueue_wins_over_the_platform_default(monkeypatch, platform, value):
    class Config(BaseConfig):
        BASE_PATH: str = "."

    monkeypatch.setattr(sys, "platform", platform)
    assert DefaultLoggerConfig(ENQUEUE=value).ENQUEUE is value
    assert LogFilesConfig(ENQUEUE=value).ENQUEUE is value

    monkeypatch.setenv("PATERA_DEFAULT_LOGGER__ENQUEUE", str(value).lower())
    monkeypatch.setenv("PATERA_LOG_FILES__ENQUEUE", str(value).lower())
    configs = Config()
    assert configs.DEFAULT_LOGGER.ENQUEUE is value
    assert configs.LOG_FILES.ENQUEUE is value


@pytest.fixture
def no_multiprocessing_locks(monkeypatch):
    """Python without _multiprocessing, as on Android and iOS."""
    monkeypatch.setitem(sys.modules, "_multiprocessing", None)
    monkeypatch.delitem(sys.modules, "multiprocessing.synchronize", raising=False)


def test_default_logging_starts_on_a_phone(
    make_app, monkeypatch, no_multiprocessing_locks
):
    monkeypatch.setattr(sys, "platform", "ios")
    app = make_app(DEFAULT_LOGGER={"LEVEL": "ERROR"}, LOG_FILES={})
    app.logger.info("on a phone")
    assert "on a phone" in [r["message"] for r in app.log_files.read()]


@pytest.mark.parametrize("setting", ["DEFAULT_LOGGER", "LOG_FILES"])
def test_enqueue_without_locks_fails_with_the_settings_name(
    make_app, no_multiprocessing_locks, setting
):
    with pytest.raises(RuntimeError, match=rf"{setting}\.ENQUEUE is on") as error:
        make_app(**{setting: {"ENQUEUE": True}})
    assert f"PATERA_{setting}__ENQUEUE=false" in str(error.value)
    assert isinstance(error.value.__cause__, ImportError)


def test_other_sink_errors_are_not_blamed_on_enqueue(tmp_path):
    folder = tmp_path / "app.jsonl"
    folder.mkdir()
    with pytest.raises(OSError):
        add_sink(folder.as_posix(), "LOG_FILES", enqueue=True)


def test_unknown_default_logger_key_fails_at_startup(make_app):
    with pytest.raises(ValidationError):
        make_app(DEFAULT_LOGGER={"LEVEL": "ERROR", "ENQUE": False})


def test_records_are_written_as_json_lines(make_app):
    app = make_app()
    app.logger.bind(request_id="abc").info("hello {}", "world")
    try:
        raise RuntimeError("boom")
    except RuntimeError:
        app.logger.exception("failed")

    path = Path(app.root_path) / "logs" / "patera.jsonl"
    assert app.log_files.path == path
    records = [r for r in _lines(path) if r["message"] in {"hello world", "failed"}]
    hello, failed = records
    assert hello["level"] == "INFO"
    assert hello["logger_name"] == "Patera Logger"
    assert hello["function"] == "test_records_are_written_as_json_lines"
    assert hello["file"] == "test_logging.py"
    assert hello["extra"] == {"request_id": "abc"}
    for key in ("time", "name", "line", "process", "thread"):
        assert key in hello
    assert failed["level"] == "ERROR"
    assert "RuntimeError: boom" in failed["exception"]
    assert "exception" not in hello


def test_level_filters_file_records(make_app):
    app = make_app(LOG_FILES={"ENQUEUE": False, "LEVEL": "WARNING"})
    app.logger.info("quiet")
    app.logger.warning("loud")
    messages = [r["message"] for r in app.log_files.read()]
    assert "loud" in messages and "quiet" not in messages


def test_rotation_keeps_the_configured_number_of_files(make_app):
    app = make_app(
        LOG_FILES={"ENQUEUE": False, "ROTATION": 1500, "FILE_COUNT": 3, "LEVEL": "INFO"}
    )
    for i in range(60):
        app.logger.info(f"message {i}")

    files = app.log_files.files()
    assert len(files) == 3
    assert files[0] == app.log_files.path
    assert all(p.suffix == ".jsonl" and p.name.startswith("patera.") for p in files)

    records = app.log_files.read()
    numbers = [
        int(r["message"].split()[1])
        for r in records
        if r["message"].startswith("message")
    ]
    assert numbers == sorted(numbers)
    assert numbers[-1] == 59
    assert numbers[0] > 0  # the oldest files were deleted

    newest = app.log_files.read(limit=5)
    assert [r["message"] for r in newest] == [f"message {i}" for i in range(55, 60)]


def test_disabled_log_files_write_nothing(make_app):
    app = make_app(LOG_FILES={"ENABLED": False})
    app.logger.error("not stored")
    assert app.log_files.sink_id is None
    assert app.log_files.read() == []
    assert not app.log_files.path.exists()


def test_reader_skips_incomplete_lines(tmp_path):
    files = JsonLogFiles(LogFilesConfig(PATH="app.jsonl"), tmp_path)
    files.path.write_text(
        '{"message": "one"}\n\n["not", "a", "record"]\n{"message": "two"}\n{"mess',
        encoding="utf-8",
    )
    assert [r["message"] for r in files.read()] == ["one", "two"]


async def test_read_async_and_shutdown_detaches_the_sink(make_app, client_for):
    app = make_app()
    async with client_for(app):
        assert app.log_files.sink_id is not None
        app.logger.info("during lifespan")
        records = await app.log_files.read_async()
        assert any(r["message"] == "during lifespan" for r in records)
    assert app.log_files.sink_id is None


async def test_startup_is_logged_and_the_banner_can_be_disabled(
    make_app, client_for, capsys
):
    app = make_app(LOG_FILES={"ENQUEUE": False, "LEVEL": "INFO"})  # banner off
    async with client_for(app) as client:
        await client.get("/missing")
    assert "Patera" not in capsys.readouterr().out
    started = [r for r in app.log_files.read() if " started in " in r["message"]]
    assert len(started) == 1
    assert started[0]["message"].endswith(
        f"mode at {app.configs.PROTOCOL}://{app.configs.HOST}:{app.configs.PORT}"
        f"{app.url_prefix}"
    )

    app = make_app(STARTUP_BANNER=True)
    async with client_for(app) as client:
        await client.get("/missing")
    assert f"{app.configs.HOST}:{app.configs.PORT}" in capsys.readouterr().out


def test_startup_banner_waits_for_queued_logs_and_is_one_write(monkeypatch):
    import io
    import sys
    import time

    from loguru import logger

    from patera.patera import print_startup_message

    events: list[tuple[str, str]] = []

    def slow_sink(message):
        # A background writer that falls behind, like a busy console.
        time.sleep(0.02)
        events.append(("log", message.record["message"]))

    class RecordingStdout(io.StringIO):
        def write(self, text):
            events.append(("stdout", text))
            return super().write(text)

    sink_id = logger.add(slow_sink, enqueue=True, format="{message}")
    monkeypatch.setattr(sys, "stdout", RecordingStdout())
    try:
        for number in range(3):
            logger.info(f"queued {number}")
        print_startup_message("localhost", 3000, True, app_name="Demo")
    finally:
        logger.remove(sink_id)

    assert events[:3] == [("log", f"queued {n}") for n in range(3)]
    assert [kind for kind, _ in events[3:]] == ["stdout"]
    banner = events[3][1]
    assert banner.index("A Fast, Simple") < banner.index("Demo is running")
    assert "Port:    3000" in banner


async def test_app_prints_the_whole_banner_once(make_app, client_for, capsys):
    from patera.patera import startup_banner

    app = make_app(STARTUP_BANNER=True)
    async with client_for(app) as client:
        await client.get("/missing")
    out = capsys.readouterr().out
    expected = startup_banner(
        app.configs.HOST,
        app.configs.PORT,
        app.configs.DEBUG,
        app_name=app.app_name,
        scheme=app.configs.PROTOCOL,
        url_prefix=app.url_prefix,
    )
    assert out.count(expected) == 1
    assert out.count("A Fast, Simple") == 1
