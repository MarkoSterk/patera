"""
Shared base of services and extensions.

``Component`` holds what services (``patera.service.Service``) and extensions
(``patera.base_extension.BaseExtension``) have in common: the application
reference, configuration looked up by class name, the ``init()`` hook and a
slot in the application's registry. Subclass ``Service`` or
``BaseExtension``, never ``Component`` itself.
"""

from __future__ import annotations

from contextvars import ContextVar
from typing import TYPE_CHECKING, Any, ClassVar, Generic, TypeVar, cast

from pydantic import BaseModel

from .injectable import Injectable, is_request_scoped, resolve_component_configs

if TYPE_CHECKING:
    from .patera import Patera

AppT = TypeVar("AppT", bound="Patera[Any]")
ConfT = TypeVar("ConfT", bound=BaseModel, default=BaseModel)

#: The components under construction, outermost first. A context variable,
#: so request-scoped services built concurrently (in different tasks or
#: worker threads) never see each other's constructions.
_constructing: ContextVar[tuple["Component[Any, Any]", ...]] = ContextVar(
    "patera_constructing_components", default=()
)


class Component(Injectable, Generic[AppT, ConfT]):
    """
    Base of ``Service`` and ``BaseExtension``.

    Construction resolves the injected dependencies, registers the instance
    in the application's registry and calls ``init()``. Subclasses decide in
    ``_construct`` how much of the application that may touch.
    """

    #: Whether ``init()`` may register controllers, routes, middleware and
    #: the like with the application (see ``ensure_registration_allowed``).
    _may_register: ClassVar[bool] = False

    _app: AppT

    def __init__(self, app: AppT) -> None:
        self._app = app
        token = _constructing.set((*_constructing.get(), self))
        self._extension_initializing = True
        try:
            self._construct()
        finally:
            _constructing.reset(token)
            self._extension_initializing = False

    def _construct(self) -> None:
        raise TypeError(
            f"{type(self).__name__} must subclass Service or BaseExtension, "
            "not Component."
        )

    def init(self) -> None:
        pass

    @property
    def app(self) -> AppT:
        if self._app is None:
            raise RuntimeError(
                f"{type(self).__name__} is not initialized with a Patera app."
            )
        return self._app

    @property
    def configs(self) -> ConfT:
        """
        Returns the component's configuration instance.

        The configuration is looked up by the component's UPPER_SNAKE_CASE
        class name. Dictionaries are validated with the declared config model
        and a missing configuration falls back to the model's defaults.
        """
        cached = self.__dict__.get("_resolved_configs")
        if cached is None:
            cached = resolve_component_configs(self, Component)
            self.__dict__["_resolved_configs"] = cached
        return cast(ConfT, cached)

    @property
    def nice_name(self) -> str | None:
        """Returns nice name of the component or None"""
        return getattr(self.configs, "NICE_NAME", None)


def ensure_registration_allowed(app: Any, what: str) -> None:
    """
    Raises RuntimeError when the component being constructed is a service.

    Services hold application logic and leave the application's surface as
    it is: only extensions register controllers, routes, middleware, CLI
    controllers, exception handlers, templates, URL aliases and request
    observers. Startup and shutdown methods are allowed for both. An
    extension constructed while a service is (an injected dependency, for
    example) may still register.
    """
    stack = _constructing.get()
    if not stack or stack[-1]._may_register or stack[-1]._app is not app:
        return
    name = type(stack[-1]).__name__
    raise RuntimeError(
        f"{name} is a Service and cannot register {what}. Services hold "
        f"application logic and do not change the application; make {name} "
        "a BaseExtension if it has to."
    )


def ensure_lifecycle_registration_allowed(app: Any, what: str) -> None:
    """
    Raises RuntimeError when a request-scoped service being constructed adds
    a startup or shutdown method: it lives for one request, after startup
    and before shutdown. Use ``dispose()`` for its cleanup.
    """
    stack = _constructing.get()
    if not stack or stack[-1]._app is not app:
        return
    if is_request_scoped(type(stack[-1])):
        name = type(stack[-1]).__name__
        raise RuntimeError(
            f"{name} is request-scoped and cannot add {what}: it lives for one "
            "request. Release its resources in dispose()."
        )
