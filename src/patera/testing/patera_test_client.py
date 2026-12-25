"""
Test client class
"""

import sys
from typing import TYPE_CHECKING, Any, cast

try:
    from asgi_lifespan import LifespanManager
    from httpx import AsyncClient, ASGITransport
except ImportError as exc:  # pragma: no cover - depends on the installed extra
    raise ImportError(
        'The test client needs the "testing" extra: pip install "patera[testing]"'
    ) from exc

if TYPE_CHECKING:
    from ..patera import Patera


class PateraTestClient:
    """
    Test client class for testing of Patera applications

    Use it as an async context manager. An exception in a startup method is
    raised on entering, and one in a shutdown method on leaving.
    """

    def __init__(self, app: "Patera[Any]", base_url: str = "http://testserver"):
        self.app = app
        self._lifespan: LifespanManager = cast(LifespanManager, None)
        self._transport: ASGITransport = cast(ASGITransport, None)
        self.client: AsyncClient = cast(AsyncClient, None)
        self.base_url: str = base_url

    async def __aenter__(self):
        # Starts up app with lifespan events (triggers startup methods)
        self._lifespan = LifespanManager(self._raising_app)
        await self._lifespan.__aenter__()

        self._transport = ASGITransport(app=self.app)
        self.client = AsyncClient(transport=self._transport, base_url=self.base_url)
        return self

    async def __aexit__(self, exc_type, exc_val, exc_tb):
        try:
            # Closes the underlying HTTPX client
            if self.client is not None:
                await self.client.aclose()

            # Executes app shutdown with lifespan events (triggers shutdown methods)
            if self._lifespan is not None:
                await self._lifespan.__aexit__(exc_type, exc_val, exc_tb)
        finally:
            self.client = cast(AsyncClient, None)
            self._transport = cast(ASGITransport, None)
            self._lifespan = cast(LifespanManager, None)

    async def _raising_app(self, scope, receive, send):
        """
        The application for LifespanManager, which ignores the "failed"
        messages and would wait for its timeout. Raises the error instead.
        """

        async def send_or_raise(message):
            if message["type"] in (
                "lifespan.startup.failed",
                "lifespan.shutdown.failed",
            ):
                # The application sends the message while it handles the error.
                raise sys.exception() or RuntimeError(message.get("message", ""))
            await send(message)

        await self.app(scope, receive, send_or_raise)

    async def request(self, method: str, path: str, **kwargs):
        if self.client is None:
            raise RuntimeError(
                "PateraTestClient must be used as an async context manager."
            )
        return await self.client.request(method, path, **kwargs)

    async def get(self, path: str, **kwargs):
        return await self.request("GET", path, **kwargs)

    async def post(self, path: str, **kwargs):
        return await self.request("POST", path, **kwargs)

    async def put(self, path: str, **kwargs):
        return await self.request("PUT", path, **kwargs)

    async def patch(self, path: str, **kwargs):
        return await self.request("PATCH", path, **kwargs)

    async def delete(self, path: str, **kwargs):
        return await self.request("DELETE", path, **kwargs)

    async def head(self, path: str, **kwargs):
        return await self.request("HEAD", path, **kwargs)

    async def options(self, path: str, **kwargs):
        return await self.request("OPTIONS", path, **kwargs)

    async def close(self):
        if self.client is not None:
            await self.client.aclose()
