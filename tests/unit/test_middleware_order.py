"""
Middleware positions: framework orders, application orders, relative
placement with before= / after=, and the chain report.
"""

from __future__ import annotations

import pytest

from patera.controller import Controller, get, path
from patera.middleware import ORDER_TIERS, MiddlewareBase, middleware

CALLS: list[str] = []


def _mw(name: str, **attrs) -> type[MiddlewareBase]:
    """A middleware class that records its name on the way in."""

    async def run(self, req):
        CALLS.append(name)
        return await self.next(req)

    return type(name, (MiddlewareBase,), {"middleware": run, **attrs})


def _framework(name: str, order: int) -> type[MiddlewareBase]:
    return _mw(name, _middleware=True, _order_=order)


def _chain(app, *classes: type) -> list[str]:
    """Names of the given classes in chain order, outermost first."""
    wanted = set(classes)
    return [
        cls.__name__ for cls in app._core_middleware.resolve_chain() if cls in wanted
    ]


def test_framework_orders_cannot_collide(make_app):
    first = _framework("FirstSession", -150)
    second = _framework("SecondSession", -150)
    app = make_app()
    app.register_middleware(first)
    with pytest.raises(ValueError, match="both claim order -150"):
        app.register_middleware(second)


def test_application_orders_may_tie_and_keep_registration_order(make_app):
    one = middleware(order=10)(_mw("One"))
    two = middleware(order=10)(_mw("Two"))
    three = middleware(order=5)(_mw("Three"))
    app = make_app(middleware=[one, two, three])
    assert _chain(app, one, two, three) == ["Three", "One", "Two"]
    assert app._middleware_placements[two].order == 10  # not renumbered


@path("/ping")
class PingApi(Controller):
    @get("/")
    async def ping(self, req):
        return req.res.text("pong")


async def test_before_and_after_place_middleware_among_framework_layers(
    make_app, client_for
):
    session = _framework("Session", -150)
    auth = _framework("Auth", -149)
    request_id = middleware(before=auth)(_mw("RequestId"))
    audit = middleware(after=session)(_mw("Audit"))
    timing = middleware(order=10)(_mw("Timing"))

    app = make_app(
        controllers=[PingApi], middleware=[timing, request_id, audit, session, auth]
    )
    assert _chain(app, session, auth, request_id, audit, timing) == [
        "Session",
        "Audit",
        "RequestId",
        "Auth",
        "Timing",
    ]

    CALLS.clear()
    async with client_for(app) as client:
        assert (await client.get("/ping/")).text == "pong"
    assert CALLS == ["Session", "Audit", "RequestId", "Auth", "Timing"]


def test_relative_placements_keep_registration_order_and_stay_adjacent(make_app):
    anchor = middleware(order=10)(_mw("Anchor"))
    first = middleware(after=anchor)(_mw("First"))
    nested = middleware(after=first)(_mw("Nested"))
    second = middleware(after=anchor)(_mw("Second"))
    outer_a = middleware(before=anchor)(_mw("OuterA"))
    outer_b = middleware(before=anchor)(_mw("OuterB"))

    app = make_app(middleware=[anchor, first, nested, second, outer_a, outer_b])
    assert _chain(app, anchor, first, nested, second, outer_a, outer_b) == [
        "OuterA",
        "OuterB",
        "Anchor",
        "First",
        "Nested",
        "Second",
    ]


def test_register_middleware_accepts_before_and_after(make_app):
    anchor = middleware(order=10)(_mw("Anchor"))
    placed = _mw("Placed", _middleware=True)
    app = make_app(middleware=[anchor])
    app.register_middleware(placed, before=anchor)
    assert _chain(app, anchor, placed) == ["Placed", "Anchor"]
    assert app._middleware_placements[placed].source == "register_middleware"


def test_missing_anchor_fails_when_the_chain_is_built(make_app):
    absent = middleware(order=10)(_mw("Absent"))
    placed = middleware(before=absent)(_mw("Placed"))
    app = make_app(middleware=[placed])
    with pytest.raises(
        ValueError, match="placed before Absent, which is not registered"
    ):
        app.build()


def test_placement_matches_a_registered_subclass(make_app):
    base = _mw("BaseAuth", _order_=-150)
    app_auth = middleware(type("AppAuth", (base,), {}))
    request_id = middleware(before=base)(_mw("RequestId"))
    app = make_app(middleware=[app_auth, request_id])
    assert _chain(app, app_auth, request_id) == ["RequestId", "AppAuth"]


def test_placement_against_several_subclasses_is_ambiguous(make_app):
    base = _mw("BaseLayer")
    one = middleware(order=10)(type("LayerOne", (base,), {}))
    two = middleware(order=11)(type("LayerTwo", (base,), {}))
    placed = middleware(after=base)(_mw("Placed"))
    app = make_app(middleware=[one, two, placed])
    with pytest.raises(ValueError, match="matches several registered middleware"):
        app.build()


def test_placement_cycles_are_rejected(make_app):
    first = _mw("First", _middleware=True)
    second = _mw("Second", _middleware=True)
    app = make_app()
    app.register_middleware(first, before=second)
    app.register_middleware(second, before=first)
    with pytest.raises(ValueError, match="cycle"):
        app.build()


def test_position_validation():
    anchor = middleware(order=10)(_mw("Anchor"))
    with pytest.raises(ValueError, match="order and before"):
        middleware(order=10, before=anchor)
    with pytest.raises(TypeError, match="must be a middleware class"):
        middleware(after=object)  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="relative to itself"):
        middleware(before=anchor)(anchor)


def test_chain_report_lists_every_middleware_outermost_first(make_app):
    session = _framework("Session", -150)
    request_id = middleware(before=session)(_mw("RequestId"))
    timing = middleware(order=10)(_mw("Timing"))
    app = make_app(middleware=[timing, request_id, session])

    report = app._core_middleware.format_chain()
    lines = report.splitlines()
    assert lines[0].startswith("Middleware chain (outermost first")
    request_line = next(i for i, line in enumerate(lines) if "RequestId" in line)
    session_line = next(i for i, line in enumerate(lines) if " Session " in line)
    timing_line = next(i for i, line in enumerate(lines) if "Timing" in line)
    assert request_line < session_line < timing_line
    assert "before Session, @middleware" in lines[request_line]
    assert "-150" in lines[session_line]
    assert "order -150, framework order" in lines[session_line]
    assert "order 10, @middleware" in lines[timing_line]
    assert lines[-1].strip() == "-> endpoint"


def test_chain_report_is_logged_only_in_debug(make_app):
    for debug in (True, False):
        app = make_app(DEBUG=debug)
        logged: list[str] = []
        sink = app.logger.add(lambda m: logged.append(str(m)), level="INFO")
        try:
            app.build()
        finally:
            app.logger.remove(sink)
        assert any("Middleware chain" in line for line in logged) is debug


def test_every_framework_order_is_listed_in_order_tiers():
    from patera.cors.cors_mw import CORSMiddleware
    from patera.auth import Authentication
    from patera.database.sql.sql_database_manager import SqlDatabaseManagerMiddleware
    from patera.desktop.ui.server import DesktopUIGuard
    from patera.joltui.interface import _JoltuiDispatchMiddleware
    from patera.telemetry.middleware import TelemetryMiddleware

    listed = {key for key in ORDER_TIERS if key.lstrip("-").isdigit()}
    for cls in (
        CORSMiddleware,
        Authentication,
        SqlDatabaseManagerMiddleware,
        DesktopUIGuard,
        _JoltuiDispatchMiddleware,
    ):
        assert str(cls._order_) in listed, cls.__name__
    assert TelemetryMiddleware._order_ <= -200  # the "<= -200" tier
