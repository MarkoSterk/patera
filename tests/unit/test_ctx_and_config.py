from __future__ import annotations

from typing import Annotated, Optional, Union

import pytest
from pydantic import BaseModel, Field, ValidationError

from patera.ctx import (
    bind_context_value,
    bind_session,
    current_request,
    get_request_context,
    has_request_context,
    request_context,
)


def test_no_context_outside_requests():
    assert not has_request_context()
    with pytest.raises(RuntimeError):
        current_request.app
    with pytest.raises(RuntimeError):
        get_request_context()


def test_request_context_values():
    with request_context(app="APP", request="REQ", controller="CTRL"):
        assert has_request_context()
        assert current_request.app == "APP"
        assert current_request.req == "REQ"
        assert current_request.controller == "CTRL"
        current_request.user = "ana"
        current_request.roles = ["admin"]
        current_request.set("k", 1)
        assert current_request.user == "ana"
        assert current_request.roles == ["admin"]
        assert current_request.get("k") == 1
        assert current_request.get("missing", 2) == 2
        with bind_context_value("user", "bob"):
            assert current_request.user == "bob"
        assert current_request.user == "ana"
    assert not has_request_context()


def test_bind_session_restores_and_cleans_up():
    with request_context(app="APP"):
        ctx = get_request_context()
        assert current_request.session("main") is None
        with bind_session("main", "S1"):
            assert current_request.session("main") == "S1"
            with bind_session("main", "S2"):
                assert current_request.session("main") == "S2"
            assert current_request.session("main") == "S1"
        # The empty session container is removed again.
        assert ctx.sessions is None


class Nested(BaseModel):
    URI: str = "sqlite://"


def test_get_conf_nested_and_defaults(make_app):
    app = make_app(
        DB=Nested(URI="postgres://x"),
        PLAIN={"INNER": {"VALUE": 5}},
        NONE_VALUE=None,
    )
    assert app.get_conf("DB.URI") == "postgres://x"
    assert app.get_conf("PLAIN.INNER.VALUE") == 5
    assert app.get_conf("PLAIN.INNER.MISSING", "d") == "d"
    assert app.get_conf("MISSING.ANYTHING", "d") == "d"
    assert app.get_conf("NONE_VALUE", "d") == "d"
    assert app.get_conf("APP_NAME") == "Test app"


def test_env_variables_override_configs(make_app, monkeypatch):
    monkeypatch.setenv("PATERA_PORT", "8123")
    monkeypatch.setenv("PATERA_DEBUG", "false")
    app = make_app()
    assert app.configs.PORT == 8123
    assert app.configs.DEBUG is False


def test_value_to_bool():
    from patera import BaseConfig

    assert BaseConfig.value_to_bool("true")
    assert BaseConfig.value_to_bool(1)
    assert not BaseConfig.value_to_bool("no")


def test_version_is_installed_package_version():
    import importlib.metadata

    from patera.patera import PATERA_VERSION

    assert PATERA_VERSION == importlib.metadata.version("patera")


class _Service(BaseModel):
    URL: str
    MODEL: str
    API_KEY: str | None = None
    TIMEOUT: int = 60


def test_env_variable_changes_one_field_of_a_nested_default(monkeypatch):
    from patera import BaseConfig

    class Config(BaseConfig):
        BASE_PATH: str = "."
        SERVICE: _Service = _Service(URL="https://api.example.com", MODEL="small")

    monkeypatch.setenv("PATERA_SERVICE__API_KEY", "secret")
    monkeypatch.setenv("PATERA_SERVICE__TIMEOUT", "5")
    configs = Config()
    # The other fields keep the class default instead of failing as "missing".
    assert configs.SERVICE == _Service(
        URL="https://api.example.com", MODEL="small", API_KEY="secret", TIMEOUT=5
    )


class _Window(BaseModel):
    WIDTH: int = 1024
    TITLE: str | None = None


def test_a_declared_settings_model_is_built_from_the_environment(monkeypatch):
    from pydantic import ValidationError

    from patera import BaseConfig

    class Config(BaseConfig):
        BASE_PATH: str = "."
        SERVICE: _Service  # declared, no value in the class
        WINDOW: _Window

    for name in (
        "PATERA_SERVICE__URL",
        "PATERA_SERVICE__MODEL",
        "PATERA_WINDOW__WIDTH",
    ):
        monkeypatch.delenv(name, raising=False)

    # Nothing in the environment: the models' defaults, and the required
    # fields are reported by name.
    with pytest.raises(ValidationError) as caught:
        Config()
    assert {error["loc"] for error in caught.value.errors()} == {
        ("SERVICE", "URL"),
        ("SERVICE", "MODEL"),
    }

    # What the environment sets, plus the defaults for the rest.
    monkeypatch.setenv("PATERA_SERVICE__URL", "https://api.example.com")
    monkeypatch.setenv("PATERA_SERVICE__MODEL", "small")
    configs = Config()
    assert configs.SERVICE == _Service(URL="https://api.example.com", MODEL="small")
    assert configs.WINDOW == _Window()  # no variable at all: every default

    monkeypatch.setenv("PATERA_WINDOW__WIDTH", "1300")
    assert Config().WINDOW == _Window(WIDTH=1300)
    # A value given in code still wins over the defaults.
    assert Config(WINDOW={"TITLE": "Notes"}).WINDOW == _Window(
        WIDTH=1300, TITLE="Notes"
    )


class _Search(BaseModel):
    LIMIT: int = 5
    MODEL: str = Field("small", alias="model_name")


class _Assistant(BaseModel):
    KEY: str = "none"
    SEARCH: Optional[_Search] = None
    PRESET: Optional[_Search] = _Search(LIMIT=7)
    INDEXES: dict[str, _Search] = {}
    LABELS: dict[str, str] = {}
    CHOICE: Union[int, Annotated[_Search, "note"], None] = None


def _assistant_config():
    from patera import BaseConfig

    class Config(BaseConfig):
        BASE_PATH: str = "."
        ASSISTANT: _Assistant
        SERVERS: dict[str, _Search] = {}

    return Config


@pytest.mark.parametrize("source", ["environment", "file"])
def test_variables_reach_optional_models_and_dictionaries_of_models(
    monkeypatch, tmp_path, source
):
    variables = {
        "PATERA_ASSISTANT__SEARCH__LIMIT": "4",
        "PATERA_ASSISTANT__SEARCH__MODEL_NAME": "large",
        "PATERA_ASSISTANT__PRESET__LIMIT": "8",
        "PATERA_ASSISTANT__INDEXES__MAIN__LIMIT": "3",
        "PATERA_ASSISTANT__LABELS__Name": "x",
        "PATERA_ASSISTANT__CHOICE__LIMIT": "2",
        "PATERA_SERVERS__EU__LIMIT": "1",
    }
    if source == "environment":
        for name, value in variables.items():
            monkeypatch.setenv(name, value)
        config = _assistant_config()()
    else:
        path = tmp_path / "settings.env"
        path.write_text("".join(f"{n}={v}\n" for n, v in variables.items()))
        config = _assistant_config()(_env_file=path)
    assistant = config.ASSISTANT
    assert assistant.KEY == "none"
    assert (assistant.SEARCH.LIMIT, assistant.SEARCH.MODEL) == (4, "large")
    assert assistant.PRESET.LIMIT == 8
    assert assistant.INDEXES["main"].LIMIT == 3
    assert assistant.LABELS == {"name": "x"}  # keys of a dictionary stay lower case
    assert assistant.CHOICE.LIMIT == 2
    assert config.SERVERS["eu"].LIMIT == 1


def test_a_variable_for_one_field_wins_over_json_for_the_model(monkeypatch):
    monkeypatch.setenv(
        "PATERA_ASSISTANT__SEARCH", '{"LIMIT": 4, "model_name": "large"}'
    )
    monkeypatch.setenv("PATERA_ASSISTANT__SEARCH__LIMIT", "6")
    search = _assistant_config()().ASSISTANT.SEARCH
    assert (search.LIMIT, search.MODEL) == (6, "large")


def test_a_misspelt_field_of_an_optional_model_is_reported(monkeypatch):
    from patera import BaseConfig

    class Strict(BaseModel, extra="forbid"):
        LIMIT: int = 5

    class Outer(BaseModel):
        SEARCH: Optional[Strict] = None

    class Config(BaseConfig):
        BASE_PATH: str = "."
        OUTER: Outer

    monkeypatch.setenv("PATERA_OUTER__SEARCH__LIMIT", "4")
    assert Config().OUTER.SEARCH == Strict(LIMIT=4)
    monkeypatch.setenv("PATERA_OUTER__SEARCH__LIMT", "4")
    with pytest.raises(ValidationError, match="limt"):
        Config()


def test_arguments_win_over_variables_in_optional_models(monkeypatch):
    monkeypatch.setenv("PATERA_ASSISTANT__SEARCH__LIMIT", "4")
    config = _assistant_config()(ASSISTANT={"SEARCH": {"LIMIT": 9}})
    assert config.ASSISTANT.SEARCH.LIMIT == 9
