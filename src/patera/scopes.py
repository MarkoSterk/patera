"""
Service scopes: one instance per application (the default) or per request.

    @request_scoped
    class AuditTrail(Service["App"]):
        def init(self) -> None:
            self.entries: list[str] = []

        async def dispose(self) -> None:
            ...  # flush self.entries

Consumers inject request-scoped services like any other
(``audit: Inject[AuditTrail]``). The attribute then returns the current
request's instance on every access.
"""

from __future__ import annotations

from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from typing import Any, Optional, TypeVar

from .base_extension import BaseExtension
from .ctx import RequestContextData, RequestScopedStore, child_context, request_context
from .injectable import APP_SCOPE, REQUEST_SCOPE, SCOPE_ATTRIBUTE
from .service import Service
from .utilities import run_sync_or_async

__all__ = [
    "app_scoped",
    "request_scoped",
    "request_scope",
    "dispose_request_scope",
    "scoped_request_context",
]

ServiceT = TypeVar("ServiceT", bound=type)


def _require_service(decorator: str, cls: Any) -> None:
    """Raises TypeError unless ``cls`` is a Service subclass."""
    if isinstance(cls, type) and issubclass(cls, Service):
        return
    kind = (
        "an extension"
        if isinstance(cls, type) and issubclass(cls, BaseExtension)
        else "not a service"
    )
    raise TypeError(
        f"@{decorator} applies only to Service subclasses; "
        f"{getattr(cls, '__name__', cls)!r} is {kind}."
    )


def request_scoped(cls: ServiceT) -> ServiceT:
    """
    Marks a service as request-scoped: one instance per request, created on
    first use and disposed (``dispose()``) when the request ends. Only
    services can be request-scoped; extensions change the application and
    always live as long as it does.
    """
    _require_service("request_scoped", cls)
    setattr(cls, SCOPE_ATTRIBUTE, REQUEST_SCOPE)
    return cls


def app_scoped(cls: ServiceT) -> ServiceT:
    """
    Marks a service as application-scoped: one instance per application.
    This is the default; the decorator documents it, or resets a subclass of
    a request-scoped service. Like ``@request_scoped`` it applies only to
    services: extensions are always application-scoped.
    """
    _require_service("app_scoped", cls)
    setattr(cls, SCOPE_ATTRIBUTE, APP_SCOPE)
    return cls


async def dispose_request_scope(
    store: Optional[RequestScopedStore], logger: Any
) -> None:
    """
    Calls ``dispose()`` on the store's services in reverse creation order,
    logging failures, then closes the store so later use raises
    ``RequestScopeError``.
    """
    if store is None or store.closed:
        return
    try:
        for instance in reversed(store.order):
            dispose = getattr(instance, "dispose", None)
            if dispose is None:
                continue
            try:
                await run_sync_or_async(dispose)
            except Exception as exc:  # one failure must not skip the others
                logger.error(
                    f"dispose() of request-scoped {type(instance).__name__} "
                    f"failed: {exc}"
                )
    finally:
        store.closed = True
        store.instances.clear()
        store.order.clear()


@asynccontextmanager
async def request_scope(app: Any) -> AsyncGenerator[RequestContextData, None]:
    """
    Opens a request scope of its own, for work outside HTTP and WebSocket
    handling: background jobs, CLI commands, tests. Request-scoped services
    used inside the block are created for it and disposed when it exits.
    Inside a request, the block sees the request's user and data but gets
    fresh request-scoped services.

        async with request_scope(app):
            await reports.build()   # reports injects a request-scoped service
    """
    with child_context(app=app) as ctx:
        ctx.scoped = RequestScopedStore()
        try:
            yield ctx
        finally:
            await dispose_request_scope(ctx.scoped, app.logger)


@asynccontextmanager
async def scoped_request_context(
    app: Any, **values: Any
) -> AsyncGenerator[RequestContextData, None]:
    """
    The request context of one HTTP request or WebSocket connection, whose
    request-scoped services are disposed when it ends.
    """
    with request_context(app=app, **values) as ctx:
        try:
            yield ctx
        finally:
            await dispose_request_scope(ctx.scoped, app.logger)
