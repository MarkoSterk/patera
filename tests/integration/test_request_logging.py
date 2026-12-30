"""
Request logging: every HTTP request is logged once, with its status code.
"""

from __future__ import annotations

import inspect

import pytest

from patera import Request, Response, abort
from patera.controller import Controller, controller as controller_module, get, path

pytestmark = pytest.mark.integration


@path("/items")
class Items(Controller):
    @get("/<int:item_id>")
    async def item(self, req: Request, item_id: int) -> Response:
        if item_id == 0:
            abort("No such item", 404)
        return req.res.json({"id": item_id})

    @get("/stream")
    async def stream(self, req: Request) -> Response:
        async def rows():
            yield b"a"
            yield b"b"

        return req.res.stream(rows())

    @get("/broken")
    async def broken(self, req: Request) -> Response:
        raise RuntimeError("boom")

    @get("/unserializable")
    async def unserializable(self, req: Request) -> Response:
        return req.res.json({"value": object()})


@pytest.fixture
def request_lines(make_app):
    """Creates an app and collects its request log lines."""
    sinks = []

    def start(**config):
        app = make_app(controllers=[Items], **config)
        lines: list[str] = []

        def collect(message) -> None:
            text = message.record["message"]
            if text.startswith("HTTP re"):
                lines.append(text)

        sinks.append((app.logger, app.logger.add(collect, level="INFO")))
        return app, lines

    yield start
    for logger, sink in sinks:
        logger.remove(sink)


@pytest.mark.parametrize(
    ("method", "url", "status"),
    [
        ("GET", "/items/7?a=1", 200),
        ("HEAD", "/items/7", 200),
        ("GET", "/items/stream", 200),
        ("GET", "/items/0", 404),
        ("GET", "/nowhere", 404),
        ("POST", "/items/7", 405),
        ("GET", "/items/broken", 500),
        ("GET", "/items/unserializable", 500),
    ],
)
async def test_each_request_is_logged_once(
    request_lines, client_for, method, url, status
):
    app, lines = request_lines(DEBUG=False)
    async with client_for(app) as client:
        response = await client.request(method, url)
    assert response.status_code == status
    route, _, query = url.partition("?")
    assert len(lines) == 1
    assert lines[0].endswith(
        f"METHOD: {method}, PATH: {route}, QUERY_STRING: {query}, STATUS_CODE: {status}"
    )


async def test_an_unhandled_error_is_logged_once_in_debug_mode(
    request_lines, client_for
):
    app, lines = request_lines(DEBUG=True)
    async with client_for(app) as client:
        with pytest.raises(RuntimeError):
            await client.get("/items/broken")
    assert len(lines) == 1
    assert lines[0].endswith("PATH: /items/broken, QUERY_STRING: , STATUS_CODE: 500")


async def test_the_handler_signature_is_read_once(make_app, client_for, monkeypatch):
    app = make_app(controllers=[Items])
    async with client_for(app) as client:
        assert (await client.get("/items/1")).json() == {"id": 1}

        def fail(*args, **kwargs):
            raise AssertionError("the signature was read again")

        monkeypatch.setattr(controller_module.inspect, "signature", fail)
        assert (await client.get("/items/2")).json() == {"id": 2}
        monkeypatch.undo()
    assert inspect.signature(Items.item).parameters.keys() == {"self", "req", "item_id"}
