"""
Configuration errors that stop the application are reported in a framed
block after the queued log output, instead of one line among the logs.
"""

from __future__ import annotations

import io

import pytest
from loguru import logger
from pydantic import BaseModel

from patera import BaseConfig, Patera, Service, on_startup
from patera._app.startup_errors import report_startup_error
from patera.exceptions import ComponentConfigurationError
from patera.patera import MissingAppConfigurations, validate_config


class RatesSettings(BaseModel):
    BASE: str = "EUR"


class Rates(Service["object", RatesSettings]):  # type: ignore[type-var]
    pass


def test_report_is_framed_and_mentions_reloading_only_for_the_dev_server(monkeypatch):
    error = ComponentConfigurationError("Component settings are missing:\n- one\n- two")
    stream = io.StringIO()
    monkeypatch.delenv("PATERA_DEV_SERVER", raising=False)
    report_startup_error(error, stream)
    text = stream.getvalue()
    assert "Patera could not start" in text
    assert "  - one\n  - two" in text
    assert text.strip().startswith("=====") and text.strip().endswith("=====")
    assert "reloads" not in text
    assert "\x1b[" not in text  # no colours when not a terminal

    monkeypatch.setenv("PATERA_DEV_SERVER", "1")
    stream = io.StringIO()
    report_startup_error(error, stream)
    assert "save\n  a file, and it reloads" in stream.getvalue()


def test_config_class_errors_name_fields_without_their_values(monkeypatch):
    class Config(BaseConfig):
        BASE_PATH: str = "."
        API_KEY: str
        SECRET_KEY: str = "x"
        PORT_LIMIT: int = 5

    monkeypatch.setenv("PATERA_PORT_LIMIT", "not-a-number")
    monkeypatch.setenv("PATERA_SECRET_KEY", "super-secret-value")
    with pytest.raises(MissingAppConfigurations) as excinfo:
        validate_config(Config)
    message = str(excinfo.value)
    assert message.startswith("Invalid configuration class Config:")
    assert (
        "- API_KEY: Field required (give it a value in the class or set PATERA_API_KEY)"
        in message
    )
    assert "- PORT_LIMIT:" in message
    assert "super-secret-value" not in message
    assert "not-a-number" not in message
    assert excinfo.value.__cause__ is not None


def test_app_construction_reports_and_raises(make_app, capsys, monkeypatch):
    monkeypatch.delenv("PATERA_DEV_SERVER", raising=False)
    with pytest.raises(ComponentConfigurationError):
        make_app(extensions=[Rates])
    err = capsys.readouterr().err
    assert "Patera could not start" in err
    assert "add 'RATES: RatesSettings'" in err


def test_dev_server_exits_quietly_after_the_report(make_app, monkeypatch, capsys):
    monkeypatch.setenv("PATERA_DEV_SERVER", "1")
    with pytest.raises(SystemExit) as excinfo:
        make_app(extensions=[Rates])
    assert excinfo.value.code == 1
    assert "it reloads" in capsys.readouterr().err


def test_unrelated_errors_are_not_reported(make_app, capsys):
    class Broken(Service):
        def init(self) -> None:
            raise ValueError("a bug, not configuration")

    with pytest.raises(ValueError):
        make_app(extensions=[Broken])
    assert "Patera could not start" not in capsys.readouterr().err


def test_missing_app_decorator_is_reported(capsys):
    class Undecorated(Patera):
        pass

    with pytest.raises(MissingAppConfigurations):
        Undecorated()
    assert "Patera could not start" in capsys.readouterr().err


def _open_sinks() -> set[int]:
    return set(logger._core.handlers)  # type: ignore[attr-defined]


class BrokenService(Service):
    def init(self) -> None:
        raise ValueError("a bug, not configuration")


@pytest.mark.parametrize(
    ("options", "error"),
    [
        ({"extensions": [Rates]}, ComponentConfigurationError),
        ({"extensions": [BrokenService]}, ValueError),
        # Fails after the console sink is added and before the log files exist.
        ({"LOG_FILES": {"FILE_COUNT": "many"}}, ValueError),
    ],
)
def test_failed_construction_closes_the_log_sinks(make_app, options, error):
    before = _open_sinks()
    with pytest.raises(error):
        make_app(**options)
    assert _open_sinks() == before


def test_dev_server_exit_closes_the_log_sinks(make_app, monkeypatch):
    monkeypatch.setenv("PATERA_DEV_SERVER", "1")
    before = _open_sinks()
    with pytest.raises(SystemExit):
        make_app(extensions=[Rates])
    assert _open_sinks() == before


async def test_failed_startup_closes_the_log_sinks_after_logging(make_app, client_for):
    class FailingApp(Patera):
        @on_startup
        async def connect(self) -> None:
            raise RuntimeError("database is down")

    before = _open_sinks()
    # The queued writer must finish the record before the sinks are closed.
    app = make_app(app_base=FailingApp, LOG_FILES={"ENQUEUE": True})
    assert _open_sinks() > before
    with pytest.raises(RuntimeError, match="database is down"):
        async with client_for(app):
            pass
    assert _open_sinks() == before
    assert "database is down" in app.log_files.path.read_text()
