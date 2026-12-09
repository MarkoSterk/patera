# patera/ctx.py
from __future__ import annotations

import threading
from contextvars import ContextVar, Token
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Any, Iterator, Optional, TYPE_CHECKING

from werkzeug.local import LocalProxy

if TYPE_CHECKING:
    from .patera import Patera
    from .request import Request
    from sqlalchemy.ext.asyncio import AsyncSession


@dataclass
class ActiveSessions:
    sessions: dict[str, "AsyncSession"] = field(default_factory=dict)

    def get_session(self, session_name: str) -> "AsyncSession | None":
        return self.sessions.get(session_name)

    def set_session(self, session_name: str, session: "AsyncSession") -> None:
        self.sessions[session_name] = session

    def remove_session(self, session_name: str) -> None:
        self.sessions.pop(session_name, None)

    def is_empty(self) -> bool:
        return not self.sessions


@dataclass
class RequestScopedStore:
    """
    The request-scoped services of one request (or one ``request_scope``
    block): created on first use, disposed in reverse creation order when
    the request ends, then closed.
    """

    instances: dict[type, Any] = field(default_factory=dict)
    order: list[Any] = field(default_factory=list)
    resolving: list[type] = field(default_factory=list)
    closed: bool = False
    # Sync handlers run in worker threads with the same context.
    lock: threading.RLock = field(default_factory=threading.RLock, repr=False)


@dataclass
class RequestContextData:
    app: Optional["Patera"] = None
    request: Optional["Request"] = None
    sessions: Optional[ActiveSessions] = None
    controller: Optional[Any] = None
    user: Optional[Any] = None
    roles: Optional[list[Any]] = None
    extras: dict[str, Any] = field(default_factory=dict)
    flashed_messages: list[tuple[str, str | None]] = field(default_factory=list)
    scoped: Optional[RequestScopedStore] = None


_current_context: ContextVar[Optional[RequestContextData]] = ContextVar(
    "patera_current_context",
    default=None,
)


def _get_flashed_messages() -> list[tuple[str, str | None]]:
    ctx = _current_context.get()
    return ctx.flashed_messages if ctx is not None else []


# Resolve on use, never capture a request's list in shared Jinja globals.
flashed_messages = LocalProxy(_get_flashed_messages)


class CurrentContextProxy:
    def _ctx(self) -> RequestContextData:
        ctx = _current_context.get()
        if ctx is None:
            raise RuntimeError(
                "No active request context. This can only be used during a request."
            )
        return ctx

    @property
    def app(self):
        value = self._ctx().app
        if value is None:
            raise RuntimeError("No app.")
        return value

    @property
    def request(self):
        value = self._ctx().request
        if value is None:
            raise RuntimeError("No request.")
        return value

    @property
    def req(self):
        value = self._ctx().request
        if value is None:
            raise RuntimeError("No request.")
        return value

    @property
    def sessions(self) -> ActiveSessions | None:
        return self._ctx().sessions

    def session(self, session_name: str):
        sessions = self._ctx().sessions
        if sessions is None:
            return None
        return sessions.get_session(session_name)

    @property
    def controller(self):
        return self._ctx().controller

    @property
    def user(self):
        return self._ctx().user

    @user.setter
    def user(self, value):
        self._ctx().user = value

    @property
    def roles(self):
        return self._ctx().roles

    @roles.setter
    def roles(self, value):
        self._ctx().roles = value

    def get(self, key: str, default: Any = None) -> Any:
        return self._ctx().extras.get(key, default)

    def set(self, key: str, value: Any) -> None:
        self._ctx().extras[key] = value


current_request = CurrentContextProxy()


def has_request_context() -> bool:
    return _current_context.get() is not None


def get_request_context() -> RequestContextData:
    ctx = _current_context.get()
    if ctx is None:
        raise RuntimeError("No active request context.")
    return ctx


@contextmanager
def request_context(*, app=None, request=None, controller=None) -> Any:
    ctx = RequestContextData(
        app=app,
        request=request,
        controller=controller,
        scoped=RequestScopedStore(),
    )
    token: Token = _current_context.set(ctx)
    try:
        yield ctx
    finally:
        _current_context.reset(token)


@contextmanager
def child_context(*, app: Any = None) -> Iterator[RequestContextData]:
    """
    A context of its own for a block of work, such as a database session
    scope.

    Inside a request it keeps the request's app, request, controller, user,
    roles, shared flashed messages, request-scoped services and a copy of
    its extras, so the block still sees who is asking,
    but it has sessions of its own: the block never replaces the request's
    sessions, and the request never sees the block's. Outside a request it
    is a fresh context for ``app``.
    """
    parent = _current_context.get()
    if parent is None:
        ctx = RequestContextData(app=app)
    else:
        ctx = RequestContextData(
            app=parent.app if parent.app is not None else app,
            request=parent.request,
            controller=parent.controller,
            user=parent.user,
            roles=parent.roles,
            extras=dict(parent.extras),
            flashed_messages=parent.flashed_messages,
            # The same request: request-scoped services are shared.
            scoped=parent.scoped,
        )
    token: Token = _current_context.set(ctx)
    try:
        yield ctx
    finally:
        _current_context.reset(token)


@contextmanager
def bind_context_value(name: str, value: Any):
    ctx = get_request_context()
    previous = getattr(ctx, name)
    setattr(ctx, name, value)
    try:
        yield
    finally:
        setattr(ctx, name, previous)


@contextmanager
def bind_session(session_name: str, session: "AsyncSession"):
    ctx = get_request_context()

    if ctx.sessions is None:
        ctx.sessions = ActiveSessions()

    previous = ctx.sessions.get_session(session_name)
    ctx.sessions.set_session(session_name, session)

    try:
        yield
    finally:
        if previous is None:
            ctx.sessions.remove_session(session_name)
            if ctx.sessions.is_empty():
                ctx.sessions = None
        else:
            ctx.sessions.set_session(session_name, previous)
