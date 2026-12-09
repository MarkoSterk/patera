"""
The APP_EXTENSIONS setting: extensions named by import string in the
configuration or the environment, in addition to ``app_extensions``.
"""

from __future__ import annotations

import pytest
from pydantic import BaseModel, ValidationError

from patera import BaseConfig, BaseExtension, Service
from patera.configuration_base import settings_from_environment
from patera.controller import Controller, get, path
from patera.injectable import Inject

HERE = __name__


class ProbeConfig(BaseModel):
    LEVEL: int = 1
    NAME: str = "probe"
    TAGS: list[str] = []


class Probe(BaseExtension["object", ProbeConfig]):  # type: ignore[type-var]
    pass


class Other(BaseExtension):
    pass


class NotAnExtension:
    pass


class _Config(BaseConfig):
    BASE_PATH: str = "."


# ---- Parsing ---------------------------------------------------------------


@pytest.mark.parametrize(
    "raw, expected",
    [
        ("a.b:C, d.e:F,", ["a.b:C", "d.e:F"]),
        ('["a.b:C", " d.e:F "]', ["a.b:C", "d.e:F"]),
        ("", []),
        ("  ", []),
    ],
)
def test_environment_value_is_comma_separated_or_json(monkeypatch, raw, expected):
    monkeypatch.setenv("PATERA_APP_EXTENSIONS", raw)
    assert _Config().APP_EXTENSIONS == expected


def test_value_in_code_is_a_list():
    assert _Config(APP_EXTENSIONS=["a.b:C", " "]).APP_EXTENSIONS == ["a.b:C"]
    assert _Config().APP_EXTENSIONS == []
    with pytest.raises(ValidationError):
        _Config(APP_EXTENSIONS=[1])


# ---- Loading ---------------------------------------------------------------


def test_extensions_from_the_setting_are_created_after_app_extensions(make_app):
    app = make_app(
        extensions=[Other],
        APP_EXTENSIONS=[f"{HERE}:Probe", f"{HERE}:Other"],
    )
    assert isinstance(app.get_extension(Probe), Probe)
    sources = app._core_registrar.extension_sources
    assert list(sources.items()) == [
        (Other, "app_extensions"),
        (Probe, "APP_EXTENSIONS"),
    ]


def test_extensions_from_the_environment(make_app, monkeypatch):
    monkeypatch.setenv("PATERA_APP_EXTENSIONS", f"{HERE}:Probe")
    app = make_app()
    assert isinstance(app.get_extension(Probe), Probe)


@pytest.mark.parametrize(
    "entry, error, message",
    [
        ("no_colon_here", ValueError, "must look like 'package.module:ClassName'"),
        (
            "not_a_real_module_xyz:Thing",
            ImportError,
            "cannot import 'not_a_real_module_xyz'",
        ),
        (f"{HERE}:Missing", ImportError, "has no attribute 'Missing'"),
        (f"{HERE}:NotAnExtension", TypeError, "is not a service or extension class"),
    ],
)
def test_bad_entries_name_the_setting_and_the_entry(make_app, entry, error, message):
    with pytest.raises(error, match="APP_EXTENSIONS entry") as excinfo:
        make_app(APP_EXTENSIONS=[entry])
    assert message in str(excinfo.value)


# ---- Settings of an extension the config class does not declare ------------


def test_env_only_extension_reads_nested_variables(make_app, monkeypatch):
    monkeypatch.setenv("PATERA_PROBE__LEVEL", "5")
    monkeypatch.setenv("PATERA_PROBE__TAGS", '["a", "b"]')
    app = make_app(APP_EXTENSIONS=[f"{HERE}:Probe"])
    configs = app.get_extension(Probe).configs
    assert configs.LEVEL == 5
    assert configs.NAME == "probe"
    assert configs.TAGS == ["a", "b"]


def test_env_only_extension_reads_a_json_object(make_app, monkeypatch):
    monkeypatch.setenv("PATERA_PROBE", '{"LEVEL": 3, "NAME": "json"}')
    monkeypatch.setenv("PATERA_PROBE__NAME", "nested wins")
    app = make_app(APP_EXTENSIONS=[f"{HERE}:Probe"])
    configs = app.get_extension(Probe).configs
    assert (configs.LEVEL, configs.NAME) == (3, "nested wins")


def test_declared_settings_take_precedence_over_the_environment_fallback(
    make_app, monkeypatch
):
    monkeypatch.setenv("PATERA_PROBE__LEVEL", "9")
    app = make_app(APP_EXTENSIONS=[f"{HERE}:Probe"], PROBE=ProbeConfig(LEVEL=2))
    assert app.get_extension(Probe).configs.LEVEL == 2


def test_settings_from_environment_without_variables(monkeypatch):
    monkeypatch.delenv("PATERA_NOTHING_HERE", raising=False)
    assert settings_from_environment(_Config(), "NOTHING_HERE") is None


# ---- Reports ---------------------------------------------------------------


@path("/probe")
class ProbeUser(Controller):
    probe: Inject[Probe]

    @get("/")
    async def index(self, req):
        return req.res.text("ok")


def _logged(app_factory, **kwargs) -> tuple[object, list[str]]:
    from loguru import logger

    logged: list[str] = []
    sink = logger.add(lambda m: logged.append(str(m)), level="INFO")
    try:
        app = app_factory(**kwargs)
    finally:
        logger.remove(sink)
    return app, logged


def test_injected_setting_extension_is_reported(make_app):
    # Discovered, as in an application: registered during construction.
    files = {"api/probe_api.py": f"from {HERE} import ProbeUser  # noqa: F401\n"}
    _, logged = _logged(
        make_app, files=files, APP_EXTENSIONS=[f"{HERE}:Probe"], DEBUG=False
    )
    warnings = [line for line in logged if "comes from APP_EXTENSIONS" in line]
    assert len(warnings) == 1
    assert "ProbeUser inject it" in warnings[0]


def test_extension_list_is_logged_in_debug(make_app):
    app, logged = _logged(
        make_app, extensions=[Other], APP_EXTENSIONS=[f"{HERE}:Probe"], DEBUG=True
    )
    report = app._core_registrar.format_extensions()
    assert "  Other  extension  app_extensions" in report
    assert "  Probe  extension  APP_EXTENSIONS" in report
    assert any("Extensions (shown because DEBUG is on)" in line for line in logged)

    _, quiet = _logged(make_app, extensions=[Other], DEBUG=False)
    assert not any("Extensions (shown because DEBUG is on)" in line for line in quiet)


class TwiceRegistered(BaseExtension):
    """Registers itself under a second name too, as a database does."""

    def init(self) -> None:
        self.app._extensions["twice_alias"] = self


class Created(Service):
    twice: Inject[TwiceRegistered]


def test_extension_report_lists_each_instance_once_with_its_kind(make_app):
    app = make_app(extensions=[Created], DEBUG=True)
    lines = app._core_registrar.format_extensions().splitlines()
    twice = [line for line in lines if "TwiceRegistered" in line]
    assert len(twice) == 1
    assert twice[0].split() == [
        "TwiceRegistered",
        "extension",
        "created",
        "on",
        "demand",
    ]
    assert any(
        line.split()[:3] == ["Created", "service", "app_extensions"] for line in lines
    )
