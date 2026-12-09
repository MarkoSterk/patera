"""
Base extension class
"""

from __future__ import annotations
from typing import ClassVar

from .component import AppT, Component, ConfT
from ._app.snapshot import restore_registrations, snapshot_registrations

__all__ = ["BaseExtension", "AppT", "ConfT"]


class BaseExtension(Component[AppT, ConfT]):
    """
    Base class for extensions: injectable classes that extend the
    application itself.

    Unlike a ``Service``, an extension's ``init()`` may register
    controllers, middleware, routes, CLI controllers, exception handlers,
    templates, URL aliases, observers and startup/shutdown methods. If any
    part of construction fails, every registration made since it started,
    including those of nested dependencies, is rolled back.
    """

    _may_register: ClassVar[bool] = True

    def _construct(self) -> None:
        # Initialization is synchronous. Roll back framework registrations,
        # including nested dependencies, if any part of construction fails.
        app = self._app
        snapshot = snapshot_registrations(app)
        try:
            self._resolve_injections()
            app.add_extension(self)
            self.init()
        except BaseException:
            restore_registrations(app, snapshot)
            raise
