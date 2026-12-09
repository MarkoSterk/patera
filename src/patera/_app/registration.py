"""
Registration of controllers, routes, CLI controllers, exception handlers,
extensions, url_for aliases and startup/shutdown methods.

Part of the Patera application object; see ``patera.patera.Patera``.
"""

# mypy: check-untyped-defs = True
from __future__ import annotations

import re
import importlib
import inspect
from typing import (
    Callable,
    Type,
    TypeVar,
    cast,
)


from ..http_methods import HttpMethod
from ..utilities import (
    pascal_to_upper_snake,
)
from ..static import Static
from ..static_pages import StaticPages
from ..open_api import OpenAPIController
from ..controller import path
from ..controller import Controller
from ..exceptions import ExceptionHandler
from ..cli import CLIController
from ..injectable import (
    Injectable,
    component_settings,
    declared_config_model,
    is_request_scoped,
)
from ..middleware import MiddlewareBase
from ..exceptions.runtime_exceptions import ComponentConfigurationError
from ..base_extension import BaseExtension
from ..component import Component
from ..service import Service

from ._base import AppPart

ExtT = TypeVar("ExtT", bound=Injectable)


class Registrar(AppPart):
    """
    Registration of controllers, routes, CLI controllers, exception handlers,
    extensions, url_for aliases and startup/shutdown methods.

    Method bodies work on the application (``app``) and call its methods,
    so a Patera subclass that overrides one of them is still honoured.
    """

    __slots__ = ("extension_sources",)

    def __init__(self, app) -> None:
        super().__init__(app)
        #: Extensions created from app_extensions or APP_EXTENSIONS, with
        #: that source; extensions created by injection are not listed.
        self.extension_sources: dict[type, str] = {}

    def register_static_controller(self, base_path: str):
        app = self._app
        static_controller_dec = path(f"{base_path}", open_api_spec=False)
        static_controller = static_controller_dec(Static)
        app.register_controller(static_controller, with_url_prefix=False)  # type: ignore

    def register_static_pages_controller(self, base_path: str):
        app = self._app
        if not app.configs.USE_STATIC_PAGES:
            return

        static_pages_controller_dec = path(f"{base_path}", open_api_spec=False)
        static_pages_controller = static_pages_controller_dec(StaticPages)
        app.register_controller(static_pages_controller)
        app._url_for_alias[app.configs.STATIC_PAGES_CONTROLLER_NAME] = "StaticPages.get"

    def register_openapi_controller(self):
        app = self._app
        if not app.configs.OPEN_API:
            return

        openapi_controller_dec = path(app.configs.OPEN_API_URL, open_api_spec=False)
        openapi_controller = openapi_controller_dec(OpenAPIController)
        app.register_controller(openapi_controller)

    def add_extension(self, extension: Injectable):
        """
        Adds extension to extension map.
        """
        app = self._app
        name = pascal_to_upper_snake(extension.__class__.__name__)

        if app._extensions.get(name, None) is not None:
            return

        app._extensions[name] = extension

    def get_extension(self, extension_type: Type[ExtT]) -> ExtT:
        """
        Returns a registered extension by class.

        Example:
            db_manager = app.get_extension(SqlDatabaseManager)
        """
        app = self._app
        name = pascal_to_upper_snake(extension_type.__name__)
        extension = app._extensions.get(name)

        if extension is None:
            raise KeyError(f"Extension {extension_type.__name__!r} is not registered.")

        if not isinstance(extension, extension_type):
            raise TypeError(
                f"Registered extension {name!r} is not an instance of "
                f"{extension_type.__name__}."
            )

        return cast(ExtT, extension)

    def add_route_function(
        self,
        method: str,
        url_path: str,
        func: Callable,
        endpoint_name: str,
    ):
        """
        Adds the function to the Router.
        Raises DuplicateRouteError if a different handler already serves the
        same method and path.
        """
        app = self._app
        if method == HttpMethod.SOCKET.value:
            app._socket_router.add_route(url_path, func, [method], endpoint_name)
        else:
            app.router.add_route(url_path, func, [method], endpoint_name)

    def register_controller(
        self,
        *ctrls: "type[Controller]",
        with_url_prefix: bool = True,
    ):
        """
        Registers controller classes with the application. Their routes get
        the URL_PREFIX setting in front unless with_url_prefix is False.
        """
        app = self._app
        base_path: str = app.url_prefix if with_url_prefix else ""

        for ctrl in ctrls:
            dev_only: bool = getattr(ctrl, "_development", False)
            ignore: bool = getattr(ctrl, "_ignore", False)

            if ignore or (dev_only and not app.configs.DEBUG):
                continue

            ctrl_path: str | None = cast(
                str | None, getattr(ctrl, "_controller_path", None)
            )
            ctrl_open_api_spec = getattr(ctrl, "_include_open_api_spec")
            ctrl_open_api_tags = getattr(ctrl, "_open_api_tags", None)
            ctrl_alias = getattr(ctrl, "_alias", None)

            if ctrl_path is None:
                continue

            registered = app._controllers.get(ctrl.__name__)
            if registered is not None:
                if registered.__class__ is ctrl:
                    continue
                raise ValueError(
                    f"Two controllers are named {ctrl.__name__!r} "
                    f"({registered.__class__.__module__} and {ctrl.__module__}). "
                    "Endpoint names (url_for) are built from the class name, so "
                    "rename one of them."
                )

            ctrl_instance = ctrl(
                app,
                ctrl_path,
                ctrl_open_api_spec,
                ctrl_open_api_tags,
                ctrl_alias,
            )
            app.logger.info(f"Registering controller: {ctrl.__name__}")
            app._controllers[ctrl.__name__] = ctrl_instance
            app._json_spec = None

            endpoint_methods: dict[str, dict[str, str | Callable]] = (
                ctrl_instance.get_endpoint_methods()
            )

            for url_path, method in endpoint_methods.get(
                HttpMethod.SOCKET.value, {}
            ).items():
                app._check_socket_handler(
                    ctrl, cast(Callable, cast(dict, method)["method"])
                )

            for http_method, endpoints in endpoint_methods.items():
                for url_path, method in endpoints.items():
                    method_name: Callable = method["method"].__name__  # type: ignore

                    endpoint_name: str = (
                        f"{ctrl_instance.__class__.__name__}.{method_name}"
                    )

                    names: list[str] = [endpoint_name]

                    if ctrl_alias:
                        alias_name = f"{ctrl_alias}.{method_name}"
                        names.append(alias_name)

                    # "/" + "/hello" is "/hello", not "//hello".
                    rule = re.sub(
                        r"/{2,}", "/", base_path + ctrl_instance.path + url_path
                    )
                    for name in names:
                        app._add_route_function(
                            http_method,
                            rule,
                            cast(Callable, cast(dict, method)["method"]),
                            name,
                        )

    def register_cli_controller(self, ctrl: CLIController) -> None:
        app = self._app
        if not app._cli_mode:
            return
        if not getattr(ctrl, "_cli_controller", False):
            return
        if getattr(ctrl, "_ignore", False):
            return
        registered = app._cli_controllers.get(ctrl.ctrl_name)
        if registered is not None and registered is not ctrl:
            raise ValueError(
                f"CLI controller name {ctrl.ctrl_name!r} is used by both "
                f"{registered.__class__.__name__} and {ctrl.__class__.__name__}. "
                "Give one of them a different name."
            )
        app.logger.info(
            f"Registering CLI controller: {ctrl.ctrl_name} ({ctrl.__class__.__name__})"
        )
        app._cli_controllers[ctrl.ctrl_name] = ctrl

    def register_exception_handler(self, *handlers: "type[ExceptionHandler]"):
        """
        Registers exception handler classes with the application.

        A handler class that is already registered is skipped. A different
        class with the same name raises ValueError.
        """
        app = self._app

        for handler in handlers:
            registered = app._exception_handler_instances.get(handler.__name__)
            if registered is not None:
                if registered.__class__ is not handler:
                    raise ValueError(
                        f"Another exception handler named {handler.__name__!r} "
                        "is already registered."
                    )
                continue
            if not getattr(handler, "_exc_handler", False):
                continue
            if getattr(handler, "_ignore", False):
                continue
            app.logger.info(f"Registering exception handler: {handler.__name__}")
            handler_instance = handler(app)

            app._exception_handler_instances[handler_instance.__class__.__name__] = (
                handler_instance
            )

            handled_exceptions = handler_instance.get_exception_mapping()
            app._exception_handlers.update(handled_exceptions)

    def add_on_startup_method(self, func: Callable):
        """
        Adds method to on_startup collection.
        """
        app = self._app
        app._on_startup_methods.append(func)

    def add_on_shutdown_method(self, func: Callable):
        """
        Adds method to on_shutdown collection.
        """
        app = self._app
        app._on_shutdown_methods.append(func)

    def register_alias(self, alias: str, endpoint: str):
        """
        Registers an alias for an endpoint name.
        Useful for url_for lookups.
        """
        app = self._app
        app._url_for_alias[alias] = endpoint

    def register_app_extensions(self) -> None:
        """
        Creates the application's extensions: first those listed in the
        application class's ``app_extensions``, then those named in the
        ``APP_EXTENSIONS`` setting, in the order given. An extension listed in
        both places is created once.
        """
        app = self._app
        listed: list[tuple[type, str]] = [
            (extension, "app_extensions")
            for extension in getattr(app.__class__, "app_extensions", [])
        ]
        listed += [
            (_import_extension(entry), "APP_EXTENSIONS")
            for entry in app._configs.APP_EXTENSIONS
        ]

        for extension, source in listed:
            if not inspect.isclass(extension):
                raise TypeError(
                    "Items in 'app_extensions' must be extension classes, "
                    "not instances."
                )

            if not issubclass(extension, Component):
                raise TypeError(
                    f"App extension {extension.__name__} must inherit from "
                    "Service or BaseExtension."
                )
            if getattr(extension, "_ignore", False):
                continue
            if extension in self.extension_sources:
                continue
            self.extension_sources[extension] = source
            app.app.logger.info(
                f"Registering app extension: {extension.__name__} ({source})"
            )
            app._resolve_dependency(extension)

    def report_extensions(self, cli_mode: bool = False) -> None:
        """
        Warns about extensions named in ``APP_EXTENSIONS`` that a component
        also injects: injection creates them in every environment, so leaving
        them out of the setting does not remove them. With DEBUG on (and not
        in CLI mode), also logs every extension with where it came from.
        """
        app = self._app
        injectors = self._injectors()
        for extension, source in self.extension_sources.items():
            users = injectors.get(extension, [])
            if source == "APP_EXTENSIONS" and users:
                app.logger.warning(
                    f"Extension {extension.__name__} comes from APP_EXTENSIONS, "
                    f"but {', '.join(sorted(users))} inject it, so it is created "
                    "even where APP_EXTENSIONS does not list it. List it in "
                    "app_extensions, or stop injecting it."
                )
        if app._configs.DEBUG and not cli_mode:
            app.logger.info(self.format_extensions())

    def format_extensions(self) -> str:
        """
        A readable list of the application's extensions in creation order:
        each instance once (a database is registered under two names), with
        the Patera class it extends and where it came from: ``app_extensions``,
        ``APP_EXTENSIONS``, or created on demand, by injection or by another
        extension (a database manager creates its databases, for example).
        """
        app = self._app
        lines = ["Extensions (shown because DEBUG is on):"]
        instances = list({id(i): i for i in app._extensions.values()}.values())
        if not instances:
            lines.append("  no extensions")
        rows = [
            (
                type(instance).__name__,
                _framework_kind(type(instance)),
                self.extension_sources.get(type(instance), "created on demand"),
            )
            for instance in instances
        ]
        name_width = max((len(row[0]) for row in rows), default=0)
        kind_width = max((len(row[1]) for row in rows), default=0)
        for name, kind, source in rows:
            lines.append(f"  {name:<{name_width}}  {kind:<{kind_width}}  {source}")
        scoped = {
            target: users
            for target, users in self._injectors().items()
            if is_request_scoped(target)
        }
        if scoped:
            lines.append("Request-scoped services (one instance per request):")
            width = max(len(target.__name__) for target in scoped)
            for target in sorted(scoped, key=lambda t: t.__name__):
                users = ", ".join(sorted(scoped[target]))
                lines.append(f"  {target.__name__:<{width}}  injected by {users}")
        return "\n".join(lines)

    def components_with_settings(self) -> dict[type, type]:
        """
        Every service, extension and middleware class the application uses
        that declares a settings model, with that model: registered
        instances, middleware classes, and every class reachable through
        injection, including request-scoped services that are only created
        during requests.
        """
        app = self._app
        pending: list[type] = [type(app)]
        pending += [type(c) for c in app._controllers.values()]
        pending += [type(c) for c in app._cli_controllers.values()]
        pending += [type(h) for h in app._exception_handler_instances.values()]
        pending += [type(e) for e in app._extensions.values()]
        pending += list(app._middleware_classes.values())

        seen: set[type] = set()
        result: dict[type, type] = {}
        while pending:
            cls = pending.pop()
            if cls in seen:
                continue
            seen.add(cls)
            pending += [
                d.target_type for d in getattr(cls, "__autowires__", {}).values()
            ]
            if issubclass(cls, Component):
                model = declared_config_model(cls, Component)
            elif issubclass(cls, MiddlewareBase):
                model = declared_config_model(cls, MiddlewareBase)
            else:
                continue
            if model is not None:
                result[cls] = model
        return result

    def check_component_settings(self) -> None:
        """
        Checks, at startup, that every component with a settings model has
        its settings declared on the application's config class and valid.
        Raises one ComponentConfigurationError listing every problem.
        """
        configs = self._app.configs
        problems: list[str] = []
        components = self.components_with_settings()
        for cls in sorted(components, key=lambda c: c.__name__):
            try:
                component_settings(
                    configs, cls, components[cls], pascal_to_upper_snake(cls.__name__)
                )
            except ComponentConfigurationError as exc:
                problems.append(f"- {exc}")
        if problems:
            raise ComponentConfigurationError(
                "Component settings are missing or invalid:\n" + "\n".join(problems)
            )

    def _injectors(self) -> dict[type, list[str]]:
        """Which registered components inject which classes, by class."""
        app = self._app
        components: list[type] = [type(app)]
        components += [type(c) for c in app._controllers.values()]
        components += [type(c) for c in app._cli_controllers.values()]
        components += [type(h) for h in app._exception_handler_instances.values()]
        components += [type(e) for e in app._extensions.values()]
        components += list(app._middleware_classes.values())

        result: dict[type, list[str]] = {}
        for component in dict.fromkeys(components):
            autowires = getattr(component, "__autowires__", {})
            for definition in autowires.values():
                users = result.setdefault(definition.target_type, [])
                if component.__name__ not in users:
                    users.append(component.__name__)
        return result


def _import_extension(entry: str) -> type:
    """
    Imports one ``APP_EXTENSIONS`` entry, ``package.module:ClassName``, with
    errors that name the setting and the entry.
    """
    module_path, sep, name = entry.partition(":")
    if not sep or not module_path or not name or ":" in name:
        raise ValueError(
            f"APP_EXTENSIONS entry {entry!r} must look like 'package.module:ClassName'."
        )
    try:
        module = importlib.import_module(module_path)
    except ImportError as exc:
        raise ImportError(
            f"APP_EXTENSIONS entry {entry!r}: cannot import {module_path!r}: {exc}"
        ) from exc
    try:
        extension = getattr(module, name)
    except AttributeError:
        raise ImportError(
            f"APP_EXTENSIONS entry {entry!r}: module {module_path!r} has no "
            f"attribute {name!r}."
        ) from None
    if not (inspect.isclass(extension) and issubclass(extension, Component)):
        raise TypeError(
            f"APP_EXTENSIONS entry {entry!r} is not a service or extension "
            "class (a Service or BaseExtension subclass)."
        )
    return extension


def _framework_kind(cls: type) -> str:
    """
    The Patera class an extension builds on, for the extensions report:
    the nearest base class defined in a ``patera`` package, such as
    ``Repository`` or ``SqlDatabase``; ``service`` for a plain ``Service``
    and ``extension`` for a plain ``BaseExtension``.
    """
    plain: dict[type, str] = {Service: "service", BaseExtension: "extension"}
    for klass in cls.__mro__[1:]:
        module = klass.__module__
        if module == "patera" or module.startswith("patera."):
            return plain.get(klass, klass.__name__)
    return ""
