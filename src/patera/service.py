"""
Base class for application services.
"""

from __future__ import annotations

from typing import Any, ClassVar

from .component import AppT, Component, ConfT
from .injectable import is_request_scoped

__all__ = ["Service", "AppT", "ConfT"]


class Service(Component[AppT, ConfT]):
    """
    Base class for services: injectable classes that hold application logic.

    A service is created on first injection (or from ``app_extensions``),
    with its dependencies injected, and ``init()`` is called. By default one
    instance is shared by the whole application. A service marked with
    ``@request_scoped`` is created once per request instead, on first use,
    and its ``dispose()`` runs when the request ends. It can read its configuration
    (``self.configs``) and add startup and shutdown methods
    (``app.add_on_startup_method``), but its ``init()`` cannot register
    controllers, routes, middleware, CLI controllers, exception handlers,
    templates, URL aliases or request observers: that is what extensions
    (``BaseExtension``) are for.

    Example:
        class GreetingService(Service["App"]):
            def greet(self, name: str) -> str:
                return f"Hello, {name}!"
    """

    _may_register: ClassVar[bool] = False

    def _construct(self) -> None:
        if is_request_scoped(type(self)):
            # One instance per request, kept in the request context, never
            # in the application's registry.
            self._resolve_injections()
            self.init()
            return
        app = self._app
        name = self.configs_name
        try:
            self._resolve_injections()
            app.add_extension(self)
            self.init()
        except BaseException:
            # A service registers only itself and its own lifecycle methods;
            # dependencies it created are complete instances and stay.
            registry: dict[str, Any] = getattr(app, "_extensions", {})
            if registry.get(name) is self:
                del registry[name]
            for hooks in (
                getattr(app, "_on_startup_methods", []),
                getattr(app, "_on_shutdown_methods", []),
            ):
                hooks[:] = [
                    h for h in hooks if getattr(h, "__self__", None) is not self
                ]
            raise

    async def dispose(self) -> None:
        """
        Releases what a request-scoped service holds. Patera calls it when
        the service's request (or ``request_scope`` block) ends, in reverse
        creation order, before the request context closes. It is not called
        for application-scoped services; they use shutdown methods.
        """
