"""
Request-scoped services: one instance per request (or ``request_scope``
block), created on first use, disposed when the request ends.
"""

from __future__ import annotations

import asyncio
from typing import Any

import pytest

from patera import (
    BaseExtension,
    Request,
    Service,
    app_scoped,
    request_scope,
    request_scoped,
)
from patera.controller import Controller, get, path, socket
from patera.exceptions import CircularDependencyError, RequestScopeError
from patera.injectable import Inject, resolve_request_scoped

EVENTS: list[str] = []


class Counter(Service):
    """Application-scoped: one instance for every request."""

    def init(self) -> None:
        self.requests = 0


@request_scoped
class Trail(Service):
    """Request-scoped: collects what happens during one request."""

    counter: Inject[Counter]

    def init(self) -> None:
        self.counter.requests += 1
        self.entries: list[str] = []
        EVENTS.append(f"create Trail {id(self)}")

    async def dispose(self) -> None:
        EVENTS.append(f"dispose Trail {self.entries}")


@request_scoped
class Auditor(Service):
    """Request-scoped service that depends on another one."""

    trail: Inject[Trail]

    def record(self, entry: str) -> None:
        self.trail.entries.append(entry)

    async def dispose(self) -> None:
        EVENTS.append("dispose Auditor")


class Orders(Service):
    """Application-scoped service holding a request-scoped dependency."""

    trail: Inject[Trail]

    def place(self, item: str) -> None:
        self.trail.entries.append(f"order {item}")


LEAKED: list[asyncio.Task[Any]] = []


@path("/scope")
class ScopeController(Controller):
    trail: Inject[Trail]
    auditor: Inject[Auditor]
    orders: Inject[Orders]
    counter: Inject[Counter]

    @get("/one")
    async def one(self, req):
        self.auditor.record("audited")
        self.orders.place("tea")
        same = self.trail is self.auditor.trail is self.orders.trail
        return req.res.json(
            {"same": same, "entries": list(self.trail.entries), "id": id(self.trail)}
        )

    @get("/sync")
    def sync(self, req):
        self.trail.entries.append("sync")
        return req.res.json({"entries": list(self.trail.entries)})

    @get("/leak")
    async def leak(self, req):
        async def later() -> Any:
            await asyncio.sleep(0.05)
            return self.trail.entries

        LEAKED.append(asyncio.create_task(later()))
        return req.res.text("ok")


@pytest.fixture(autouse=True)
def _reset():
    EVENTS.clear()
    LEAKED.clear()


def test_decorators_validate_their_target():
    with pytest.raises(TypeError, match="is an extension"):
        request_scoped(type("Ext", (BaseExtension,), {}))
    with pytest.raises(TypeError, match="not a service"):
        request_scoped(type("Plain", (), {}))
    with pytest.raises(TypeError, match="@app_scoped applies only to Service"):
        app_scoped(type("Ext", (BaseExtension,), {}))
    with pytest.raises(TypeError, match="not a service"):
        app_scoped(type("Plain", (), {}))
    assert app_scoped(type("Svc", (Service,), {})).__patera_scope__ == "app"


async def test_one_instance_per_request_shared_by_all_consumers(make_app, client_for):
    app = make_app(controllers=[ScopeController])
    async with client_for(app) as client:
        first = (await client.get("/scope/one")).json()
        second = (await client.get("/scope/one")).json()
    assert first["same"] is True
    assert first["entries"] == ["audited", "order tea"]
    assert second["entries"] == ["audited", "order tea"]
    assert first["id"] != second["id"]
    assert app.get_extension(Counter).requests == 2


async def test_disposed_in_reverse_creation_order(make_app, client_for):
    app = make_app(controllers=[ScopeController])
    async with client_for(app) as client:
        await client.get("/scope/one")
    disposals = [e for e in EVENTS if e.startswith("dispose")]
    # The handler touched the auditor first; the auditor reached its Trail
    # lazily, so Trail was created second and is disposed first.
    assert disposals == ["dispose Trail ['audited', 'order tea']", "dispose Auditor"]


async def test_sync_handlers_use_the_request_instance(make_app, client_for):
    app = make_app(controllers=[ScopeController])
    async with client_for(app) as client:
        assert (await client.get("/scope/sync")).json() == {"entries": ["sync"]}
    assert "dispose Trail ['sync']" in EVENTS


def test_request_scoped_services_stay_out_of_the_registry(make_app):
    app = make_app(controllers=[ScopeController])
    names = {type(e).__name__ for e in app.extensions.values()}
    assert "Counter" in names and "Orders" in names
    assert "Trail" not in names and "Auditor" not in names


def test_use_outside_a_request_raises(make_app):
    app = make_app(controllers=[ScopeController])
    controller: Any = app.get_controller(ScopeController)
    with pytest.raises(
        RequestScopeError, match="ScopeController.trail is request-scoped"
    ):
        controller.trail
    with pytest.raises(RequestScopeError):
        app.get_extension(Orders).trail


def test_injected_attribute_cannot_be_assigned(make_app):
    app = make_app(controllers=[ScopeController])
    with pytest.raises(AttributeError, match="cannot be assigned"):
        app.get_controller(ScopeController).trail = object()  # type: ignore[union-attr]


async def test_use_after_the_request_raises(make_app, client_for):
    app = make_app(controllers=[ScopeController])
    async with client_for(app) as client:
        await client.get("/scope/leak")
        with pytest.raises(RequestScopeError, match="its request has ended"):
            await LEAKED[0]


def test_request_scoped_service_cannot_be_app_wide(make_app):
    with pytest.raises(RequestScopeError, match="Trail is request-scoped"):
        make_app(extensions=[Trail])


async def test_request_scope_block_outside_requests(make_app):
    app = make_app(controllers=[ScopeController])
    orders = app.get_extension(Orders)
    async with request_scope(app):
        orders.place("coffee")
        first = orders.trail
        assert first.entries == ["order coffee"]
    assert EVENTS[-1] == "dispose Trail ['order coffee']"
    async with request_scope(app):
        assert orders.trail is not first
    with pytest.raises(RequestScopeError):
        orders.trail


@request_scoped
class Failing(Service):
    def init(self) -> None:
        raise RuntimeError("cannot start")


@request_scoped
class AddsStartup(Service):
    def init(self) -> None:
        self.app.add_on_startup_method(lambda: None)


@request_scoped
class Loop(Service):
    def init(self) -> None:
        # LoopBack is defined below, so it is resolved by hand here.
        resolve_request_scoped(self.app, LoopBack, "Loop.other")


@request_scoped
class LoopBack(Service):
    loop: Inject[Loop]

    def init(self) -> None:
        self.loop


class UsesBroken(Service):
    failing: Inject[Failing]
    adds_startup: Inject[AddsStartup]
    loop: Inject[Loop]


async def test_construction_errors(make_app):
    app = make_app(extensions=[UsesBroken])
    service = app.get_extension(UsesBroken)
    async with request_scope(app):
        with pytest.raises(RuntimeError, match="cannot start"):
            service.failing
        with pytest.raises(RuntimeError, match="request-scoped and cannot add startup"):
            service.adds_startup
        with pytest.raises(CircularDependencyError, match="Loop -> LoopBack -> Loop"):
            service.loop


@app_scoped
class PlainCounter(Counter):
    pass


@request_scoped
class PerRequestCounter(PlainCounter):
    pass


def test_scope_is_inherited_and_can_be_reset():
    assert PerRequestCounter.__patera_scope__ == "request"
    assert PlainCounter.__patera_scope__ == "app"
    assert Trail.__patera_scope__ == "request"

    @app_scoped
    class AppTrail(Trail):
        pass

    assert AppTrail.__patera_scope__ == "app"


@path("/ws")
class SocketController(Controller):
    trail: Inject[Trail]

    @socket("/chat")
    async def chat(self, req: Request) -> None:
        await req.accept()
        first = self.trail
        message = await req.receive()
        self.trail.entries.append(str(message.get("text")))
        assert self.trail is first
        await req.send({"type": "websocket.close", "code": 1000})


async def test_websocket_connection_is_one_scope(make_app):
    app = make_app(controllers=[SocketController])
    app.build()
    incoming = [{"type": "websocket.receive", "text": "hi"}]

    async def receive():
        return incoming.pop(0) if incoming else {"type": "websocket.disconnect"}

    async def send(message):
        pass

    scope = {
        "type": "websocket",
        "path": "/ws/chat",
        "scheme": "ws",
        "query_string": b"",
        "headers": [],
        "client": ("127.0.0.1", 1),
    }
    await app(scope, receive, send)
    assert "dispose Trail ['hi']" in EVENTS


def test_debug_report_lists_request_scoped_services(make_app):
    app = make_app(controllers=[ScopeController], DEBUG=True)
    report = app._core_registrar.format_extensions()
    assert "Request-scoped services (one instance per request):" in report
    lines = [line.split() for line in report.splitlines()]
    assert ["Trail", "injected", "by", "Orders,", "ScopeController"] in lines
