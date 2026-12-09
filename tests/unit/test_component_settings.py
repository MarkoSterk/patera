"""
Component settings are declared on the application's config class and
checked at startup: every service, extension and middleware with a settings
model needs its field, and a missing or invalid one stops the application.
"""

from __future__ import annotations

import pytest
from pydantic import BaseModel

from patera import BaseExtension, Service, request_scoped
from patera.controller import Controller, get, path
from patera.exceptions import ComponentConfigurationError
from patera.injectable import Inject
from patera.middleware import MiddlewareBase, middleware


class PricesSettings(BaseModel):
    CURRENCY: str = "EUR"


class RequiredSettings(BaseModel):
    URL: str


class EmptySettings(BaseModel):
    pass


class Prices(Service["object", PricesSettings]):  # type: ignore[type-var]
    pass


class Remote(BaseExtension["object", RequiredSettings]):  # type: ignore[type-var]
    pass


class Plain(Service):
    pass


class NoOptions(Service["object", EmptySettings]):  # type: ignore[type-var]
    pass


@request_scoped
class PerRequest(Service["object", PricesSettings]):  # type: ignore[type-var]
    pass


class Holder(Service):
    per_request: Inject[PerRequest]


@middleware(order=10)
class Throttle(MiddlewareBase["object", PricesSettings]):  # type: ignore[type-var]
    async def middleware(self, req):
        return await self.next(req)


def test_one_error_lists_every_missing_field(make_app):
    with pytest.raises(ComponentConfigurationError) as excinfo:
        make_app(extensions=[Prices, Remote])
    message = str(excinfo.value)
    assert "add 'PRICES: PricesSettings'" in message
    assert "add 'REMOTE: RequiredSettings'" in message


def test_defaults_only_models_still_need_their_field(make_app):
    with pytest.raises(ComponentConfigurationError, match="PRICES"):
        make_app(extensions=[Prices])
    app = make_app(extensions=[Prices], PRICES=PricesSettings())
    assert app.get_extension(Prices).configs.CURRENCY == "EUR"


def test_invalid_and_unset_values_are_reported(make_app):
    with pytest.raises(ComponentConfigurationError, match="Invalid TestConfig.REMOTE"):
        make_app(extensions=[Remote], REMOTE={"URL": None})
    with pytest.raises(
        ComponentConfigurationError, match="TestConfig.PRICES is not set"
    ):
        make_app(extensions=[Prices], PRICES=None)


def test_components_without_settings_need_nothing(make_app):
    app = make_app(extensions=[Plain, NoOptions])
    assert app.get_extension(NoOptions).configs == EmptySettings()


def test_request_scoped_services_are_checked_at_startup(make_app):
    with pytest.raises(ComponentConfigurationError, match="PER_REQUEST"):
        make_app(extensions=[Holder])
    make_app(extensions=[Holder], PER_REQUEST=PricesSettings())


def test_middleware_registered_later_is_checked_at_build(make_app):
    app = make_app(middleware=[Throttle])
    with pytest.raises(ComponentConfigurationError, match="THROTTLE"):
        app.build()
    make_app(middleware=[Throttle], THROTTLE={"CURRENCY": "USD"}).build()


@path("/needs")
class NeedsRemote(Controller):
    remote: Inject[Remote]

    @get("/")
    async def index(self, req):
        return req.res.text("ok")


def test_injected_dependencies_of_controllers_are_checked(make_app):
    # The test helper registers controllers after construction, so the
    # check runs when the app is built.
    with pytest.raises(ComponentConfigurationError, match="REMOTE"):
        make_app(controllers=[NeedsRemote]).build()
    make_app(controllers=[NeedsRemote], REMOTE={"URL": "https://x"}).build()


def test_settings_may_exist_without_their_component(make_app):
    app = make_app(PRICES=PricesSettings(), REMOTE={"URL": "https://x"})
    assert "PRICES" not in app.extensions
