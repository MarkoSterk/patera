"""
Services (``Service``) and extensions (``BaseExtension``) are separate
classes: both are injected and registered once per application, but only an
extension may change the application while it is constructed.
"""

from __future__ import annotations

from typing import Any

import pytest
from pydantic import BaseModel

from patera import BaseExtension, Service
from patera.component import Component
from patera.controller import Controller, get, path
from patera.injectable import Inject


class GreeterConfig(BaseModel):
    GREETING: str = "Hello"


class Greeter(Service["object", GreeterConfig]):  # type: ignore[type-var]
    def init(self) -> None:
        self.ready = True

    def greet(self, name: str) -> str:
        return f"{self.configs.GREETING}, {name}!"


class Templates(BaseExtension):
    """An extension that registers something with the application."""

    def init(self) -> None:
        self.app.add_template_path("service-test-templates")


class UsesExtension(Service):
    templates: Inject[Templates]


@path("/service-test")
class AddedController(Controller):
    @get("")
    async def index(self, req):
        return req.res.text("added")


class RegistersController(Service):
    def init(self) -> None:
        self.app.register_controller(AddedController)


class RegistersAlias(Service):
    def init(self) -> None:
        self.app.register_alias("service-alias", "AddedController.index")


class Failing(Service):
    templates: Inject[Templates]

    def init(self) -> None:
        self.app.add_on_startup_method(self.start)
        raise RuntimeError("failed initialization")

    async def start(self) -> None:
        pass


class StartsUp(Service):
    started = False
    stopped = False

    def init(self) -> None:
        self.app.add_on_startup_method(self.start)
        self.app.add_on_shutdown_method(self.stop)

    async def start(self) -> None:
        type(self).started = True

    async def stop(self) -> None:
        type(self).stopped = True


@path("/hello")
class HelloController(Controller):
    greeter: Inject[Greeter]

    @get("")
    async def hello(self, req):
        return req.res.text(self.greeter.greet("world"))


def test_service_and_extension_are_separate_classes():
    assert not issubclass(Service, BaseExtension)
    assert not issubclass(BaseExtension, Service)
    assert issubclass(Service, Component)
    assert issubclass(BaseExtension, Component)


def test_component_cannot_be_constructed_directly(make_app):
    app = make_app()
    with pytest.raises(TypeError, match="must subclass Service or BaseExtension"):
        Component(app)


def test_injected_service_is_one_registered_instance(make_app):
    app = make_app(controllers=[HelloController], GREETER={"GREETING": "Hi"})
    controller: Any = app.get_controller(HelloController)
    assert isinstance(controller.greeter, Greeter)
    assert controller.greeter.ready
    assert app.get_extension(Greeter) is controller.greeter
    assert controller.greeter.greet("world") == "Hi, world!"


def test_service_can_be_listed_in_app_extensions(make_app):
    app = make_app(extensions=[Greeter], GREETER=GreeterConfig())
    assert isinstance(app.get_extension(Greeter), Greeter)


@pytest.mark.parametrize(
    "service, what",
    [(RegistersController, "controllers"), (RegistersAlias, "URL aliases")],
)
def test_service_cannot_register_with_the_application(make_app, service, what):
    app = make_app()
    with pytest.raises(RuntimeError, match=f"is a Service and cannot register {what}"):
        service(app)
    assert service.__name__ not in [type(e).__name__ for e in app.extensions.values()]
    assert app.get_controller(AddedController) is None
    assert "service-alias" not in app._url_for_alias


def test_extension_created_for_a_service_may_register(make_app):
    app = make_app(extensions=[UsesExtension])
    service = app.get_extension(UsesExtension)
    assert isinstance(service.templates, Templates)
    assert "service-test-templates" in app._all_templates_paths


def test_failed_service_is_unregistered_but_its_dependencies_stay(make_app):
    app = make_app()
    startup = list(app._on_startup_methods)
    with pytest.raises(RuntimeError, match="failed initialization"):
        Failing(app)
    assert "FAILING" not in app.extensions
    assert app._on_startup_methods == startup
    assert isinstance(app.extensions["TEMPLATES"], Templates)
    assert "service-test-templates" in app._all_templates_paths


def test_registration_is_allowed_again_after_a_service_is_constructed(make_app):
    app = make_app(extensions=[Greeter], GREETER=GreeterConfig())
    app.add_template_path("after-service")
    assert "after-service" in app._all_templates_paths


async def test_service_lifecycle_methods_run(make_app, client_for):
    StartsUp.started = StartsUp.stopped = False
    app = make_app(extensions=[StartsUp])
    async with client_for(app):
        assert StartsUp.started
    assert StartsUp.stopped


def test_service_report_kind(make_app):
    app = make_app(extensions=[Greeter, Templates], GREETER=GreeterConfig(), DEBUG=True)
    lines = app._core_registrar.format_extensions().splitlines()
    assert any(line.split()[:2] == ["Greeter", "service"] for line in lines)
    assert any(line.split()[:2] == ["Templates", "extension"] for line in lines)


def test_repository_is_a_service():
    database = pytest.importorskip("patera.database.sql.repository")
    assert issubclass(database.Repository, Service)
    assert not issubclass(database.Repository, BaseExtension)
