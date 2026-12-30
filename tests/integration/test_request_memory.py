"""
Finished requests are freed at once, not by the garbage collector.
"""

from __future__ import annotations

import gc
import weakref

import pytest

from patera import Request, Response, abort
from patera.controller import Controller, get, path

pytestmark = pytest.mark.integration

seen: list[weakref.ref] = []


class Payload(dict):
    """A dictionary that can be weakly referenced."""


@path("/memory")
class Memory(Controller):
    @get("/")
    async def ok(self, req: Request) -> Response:
        body = Payload(a=1)
        seen.extend([weakref.ref(req), weakref.ref(req.res), weakref.ref(body)])
        assert req.res.request is req
        return req.res.json(body)

    @get("/missing")
    async def missing(self, req: Request) -> Response:
        abort("No such item", 404)

    @get("/kept")
    async def kept(self, req: Request) -> Response:
        kept.append(req)
        return req.res.json({})


kept: list[Request] = []


async def test_request_response_and_body_are_freed_at_once(make_app, client_for):
    seen.clear()
    app = make_app(controllers=[Memory])
    async with client_for(app) as client:
        gc.disable()
        try:
            assert (await client.get("/memory")).json() == {"a": 1}
            assert [ref() for ref in seen] == [None, None, None]
        finally:
            gc.enable()


async def test_a_kept_request_can_still_be_read(make_app, client_for):
    kept.clear()
    app = make_app(controllers=[Memory])
    async with client_for(app) as client:
        await client.get("/memory/kept")
    request = kept.pop()
    assert request.path == "/memory/kept"
    response = request.res
    assert response.request is request
    del request
    with pytest.raises(RuntimeError, match="has ended"):
        response.request
