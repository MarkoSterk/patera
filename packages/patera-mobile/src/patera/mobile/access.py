"""
Keeps other apps out of the application.

Every app on a phone can connect to 127.0.0.1, so the port alone protects
nothing. ``AccessGuard`` wraps the whole ASGI application (pages, static
files, WebSockets) and answers 403 unless the request carries a cookie only
the app's own web view has:

- the web view opens ``/__mobile__/start?key=...`` with a random key that
  works once;
- the answer sets the cookie, a random value of its own, and redirects to
  the page.

Both values live only as long as the process. Neither is logged: these
requests end here, before the application and its request log, and the
cookie is removed from the headers the application sees.
"""

from __future__ import annotations

import hmac
import secrets
from typing import Any
from urllib.parse import parse_qs, quote, unquote, urlsplit

START_PATH = "/__mobile__/start"
COOKIE_NAME = "patera_mobile_session"
#: The cookie is worthless after the process ends. It is not a browser-session
#: cookie because iOS may restart the web view's network process, which forgets
#: those, while the app keeps running.
COOKIE_MAX_AGE = 30 * 24 * 60 * 60
#: In the page that refuses a request; the app then opens a new start address.
REFUSED_MARK = "patera-mobile-refused"
#: Start addresses that can wait to be opened.
_MAX_KEYS = 8

_REFUSED_PAGE = (
    f'<!doctype html><html lang="en" id="{REFUSED_MARK}">'
    "<title>Forbidden</title><p>This address only works inside the app.</p>"
).encode()


class AccessGuard:
    """An ASGI application that only lets the app's own web view in."""

    def __init__(self, application: Any, index_path: str = "/") -> None:
        self._application = application
        self._index_path = index_path
        self._session = secrets.token_urlsafe(32)
        self._keys: dict[str, str] = {}  # start key -> page it leads to
        # A page that was opened again at a start; replaced by the index page
        # when it fails.
        self._restored: str | None = None

    def start_path(self, page: str | None = None) -> str:
        """
        A path (with its key) that lets the web view in, once, and leads to
        ``page``, or to the index page when that fails or is not given.
        """
        key = secrets.token_urlsafe(32)
        self._keys[key] = page or self._index_path
        while len(self._keys) > _MAX_KEYS:
            del self._keys[next(iter(self._keys))]
        return f"{START_PATH}?key={key}"

    async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
        if scope["type"] == "lifespan":
            await self._application(scope, receive, send)
            return
        allowed = self._has_cookie(scope)
        if scope["type"] == "websocket":
            if allowed:
                await self._application(self._clean(scope), receive, send)
            else:
                await send({"type": "websocket.close", "code": 1008})
            return
        if scope["path"] == START_PATH:
            await self._start(scope, send, allowed)
        elif not allowed:
            await _refuse(send)
        else:
            await self._pass_on(scope, receive, send)

    async def _start(self, scope: Any, send: Any, allowed: bool) -> None:
        given = parse_qs(scope["query_string"].decode("latin-1")).get("key", [""])[0]
        page = None
        for key in list(self._keys):  # all of them, whichever matches
            if hmac.compare_digest(key.encode(), given.encode()):
                page = self._keys.pop(key)
        if page is None and not allowed:
            await _refuse(send)
            return
        headers = []
        if page is not None:
            self._restored = page if page != self._index_path else None
            cookie = (
                f"{COOKIE_NAME}={self._session}; Path=/; Max-Age={COOKIE_MAX_AGE}; "
                "HttpOnly; SameSite=Strict"
            )
            headers.append((b"set-cookie", cookie.encode("ascii")))
        await _redirect(send, page or self._index_path, headers)

    async def _pass_on(self, scope: Any, receive: Any, send: Any) -> None:
        clean = self._clean(scope)
        restored = self._restored
        if (
            restored is None
            or scope["method"] != "GET"
            or scope["path"] != _decoded_path(restored)
        ):
            await self._application(clean, receive, send)
            return

        self._restored = None
        failed = False

        async def check(message: Any) -> None:
            nonlocal failed
            if message["type"] == "http.response.start" and message["status"] >= 400:
                failed = True
                await _redirect(send, self._index_path)
            elif not failed:
                await send(message)

        await self._application(clean, receive, check)

    def _has_cookie(self, scope: Any) -> bool:
        found = False
        for name, value in scope["headers"]:
            if name.lower() != b"cookie":
                continue
            for part in value.split(b";"):
                key, _, content = part.strip().partition(b"=")
                if key == COOKIE_NAME.encode():
                    found |= hmac.compare_digest(content, self._session.encode())
        return found

    @staticmethod
    def _clean(scope: Any) -> Any:
        """The scope without this module's cookie."""
        headers = []
        for name, value in scope["headers"]:
            if name.lower() == b"cookie":
                parts = [
                    part.strip()
                    for part in value.split(b";")
                    if part.strip().partition(b"=")[0] != COOKIE_NAME.encode()
                ]
                if not parts:
                    continue
                value = b"; ".join(parts)
            headers.append((name, value))
        return {**scope, "headers": headers}


def _decoded_path(page: str) -> str:
    return unquote(urlsplit(page).path)


async def _refuse(send: Any) -> None:
    content_type = (b"content-type", b"text/html; charset=utf-8")
    await _respond(send, 403, _REFUSED_PAGE, [content_type])


async def _redirect(
    send: Any, page: str, headers: list[tuple[bytes, bytes]] | None = None
) -> None:
    location = quote(page, safe="/%:?#[]@!$&'()*+,;=~-._").encode("ascii")
    await _respond(send, 303, b"", [(b"location", location), *(headers or [])])


async def _respond(
    send: Any, status: int, body: bytes, headers: list[tuple[bytes, bytes]]
) -> None:
    await send(
        {
            "type": "http.response.start",
            "status": status,
            "headers": [
                (b"cache-control", b"no-store"),
                (b"referrer-policy", b"no-referrer"),
                (b"content-length", str(len(body)).encode()),
                *headers,
            ],
        }
    )
    await send({"type": "http.response.body", "body": body})
