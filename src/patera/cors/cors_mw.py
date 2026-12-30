"""
CORS middleware for Patera.
Handles Cross-Origin Resource Sharing (CORS) by adding appropriate headers to HTTP responses.
"""

from typing import ClassVar, Any, Callable, Optional, TYPE_CHECKING, cast
from weakref import WeakKeyDictionary
from ..http_statuses import HttpStatus
from ..middleware import MiddlewareBase

# CORS responses differ by the request's Origin; caches must key on it.
_VARY_ORIGIN = (b"vary", b"Origin")

if TYPE_CHECKING:
    from ..request import Request
    from ..response import Response


def _no_handler() -> None:
    """Stands for "no route handler" among the cached options."""


class CORSMiddleware(MiddlewareBase):
    """
    Middleware to handle CORS by adding necessary headers to HTTP responses.
    """

    _order_: ClassVar[int] = -101
    _middleware: ClassVar[bool] = True
    # Routing errors carry the global CORS headers, so a browser can read
    # them. Static resources are served without CORS headers.
    run_on_unmatched: ClassVar[bool] = True

    def __init__(self, app: Any, next_app: Any) -> None:
        super().__init__(app, next_app)
        # Weak keys: handlers created at runtime can still be freed.
        self._options: WeakKeyDictionary[Callable, dict[str, Any]] = WeakKeyDictionary()

    async def middleware(self, req: "Request") -> "Response":
        scope = req.scope
        if not req.route_matched:
            # No route, so no endpoint options: the global settings apply.
            # A preflight to an unknown path is not answered here; it gets
            # the routing error (404) like any other request.
            req.wrap_send(lambda send: self.wrap_send_without_route(scope, send))
            return await self.next(req)
        cors_opts = self._cors_options_of(cast(Callable, req.route_handler))
        origin = self._get_header(scope, "origin")
        is_preflight = (req.method == "OPTIONS") and bool(
            self._get_header(scope, "access-control-request-method")
        )

        if not cors_opts["enabled"]:
            return await self.next(req)

        if origin and self._origin_allowed(origin, cors_opts["allow_origins"]):
            if is_preflight:
                req.wrap_send(self._wrap_vary_send)
                return self._handle_preflight(scope, req, origin, cors_opts)
            # Wrap send to inject CORS headers on normal responses
            req.wrap_send(lambda send: self._wrap_cors_send(send, origin, cors_opts))
            return await self.next(req)

        # No Origin, or one that is not allowed: no CORS headers, but the
        # response still varies by Origin, so a shared cache must not hand it
        # to an allowed origin (or the other way round).
        req.wrap_send(self._wrap_vary_send)
        if origin and is_preflight:
            return req.res.json(
                {"status": "error", "message": "CORS origin not allowed"}
            ).status(HttpStatus.FORBIDDEN)
        # Simple/actual requests are passed through without CORS headers; the
        # browser then blocks cross-origin reads. Same-origin requests
        # (browsers also send Origin on them) keep working.
        return await self.next(req)

    def wrap_send_without_route(self, scope: dict, send: Callable) -> Callable:
        """
        Wraps ``send`` with the global CORS headers for a response that has no
        route handler, such as a routing error (404, 405, redirects). Returns ``send`` unchanged when
        CORS is disabled; without an allowed Origin only ``Vary: Origin`` is
        added.
        """
        opts = self._cors_options_of(None)
        origin = self._get_header(scope, "origin")
        if not opts["enabled"]:
            return send
        if not origin or not self._origin_allowed(origin, opts["allow_origins"]):
            return self._wrap_vary_send(send)
        return self._wrap_cors_send(send, origin, opts)

    def _get_header(self, scope, name: str) -> Optional[str]:
        target = name.lower().encode("latin1")
        for k, v in scope.get("headers", []):
            if k.lower() == target:
                try:
                    return v.decode("latin1")
                # pylint: disable-next=W0718
                except Exception:
                    return None
        return None

    def _normalize_list(self, v, *, upper: bool = False) -> list[str]:
        if v is None:
            return []
        if isinstance(v, str):
            v = [v]
        out = [s.strip() for s in v if s and s.strip()]
        if upper:
            out = [s.upper() for s in out]
        return out

    def _global_cors_options(self) -> dict[str, Any]:
        return {
            "enabled": self.app.get_conf("CORS_ENABLED"),
            "allow_origins": self.app.get_conf("CORS_ALLOW_ORIGINS"),
            "allow_methods": self.app.get_conf("CORS_ALLOW_METHODS"),
            "allow_headers": self.app.get_conf("CORS_ALLOW_HEADERS"),
            "expose_headers": self.app.get_conf("CORS_EXPOSE_HEADERS"),
            "allow_credentials": self.app.get_conf("CORS_ALLOW_CREDENTIALS"),
            "max_age": self.app.get_conf("CORS_MAX_AGE"),
        }

    def _cors_options_of(self, handler: Optional[Callable]) -> dict[str, Any]:
        """
        The CORS options of a route handler (None: the global ones), worked
        out on its first request. The result is shared: do not change it.
        """
        # A bound method is a new object on every access; its function is not.
        key = _no_handler if handler is None else getattr(handler, "__func__", handler)
        try:
            return self._options[key]
        except (KeyError, TypeError):
            pass
        options = self._resolve_cors_options(handler)
        try:
            self._options[key] = options
        except TypeError:  # not hashable or not weak-referenceable
            pass
        return options

    def _resolve_cors_options(self, handler: Optional[Callable]) -> dict[str, Any]:
        """
        Merge global and endpoint-level CORS options.
        If handler has @no_cors, CORS is completely disabled.
        """
        opts = self._global_cors_options()

        if handler is not None:
            # Check if handler explicitly disables CORS
            if getattr(handler, "_disable_cors", False):
                opts["enabled"] = False
                opts["allow_origins"] = self._normalize_list(opts["allow_origins"])
                return opts

            # Merge @cors decorator overrides
            overrides = getattr(handler, "_cors_options", None) or {}
            for k, v in overrides.items():
                if v is not None:
                    opts[k] = v

        opts["allow_origins"] = self._normalize_list(opts["allow_origins"])
        opts["allow_methods"] = self._normalize_list(opts["allow_methods"], upper=True)
        opts["allow_headers"] = self._normalize_list(opts["allow_headers"])
        opts["expose_headers"] = self._normalize_list(opts["expose_headers"])
        return opts

    def _origin_allowed(self, origin: Optional[str], allow_origins: list[str]) -> bool:
        if not origin:
            return True
        if "*" in allow_origins:
            return True
        return origin in allow_origins

    def _build_cors_headers_for_preflight(
        self,
        *,
        origin: str,
        request_headers: Optional[str],
        opts: dict[str, Any],
    ) -> dict[str, str]:
        allow_methods = opts["allow_methods"]
        allow_headers = opts["allow_headers"]

        # Echo requested headers if none configured
        if not allow_headers and request_headers:
            allow_headers = [h.strip() for h in request_headers.split(",") if h.strip()]

        # If "*" configured but credentials allowed: echo back the Origin
        allow_origin_value = "*"
        if opts["allow_credentials"] or ("*" not in opts["allow_origins"]):
            allow_origin_value = origin

        headers: dict[str, str] = {
            "access-control-allow-origin": allow_origin_value,
            "access-control-allow-methods": ", ".join(allow_methods),
            "access-control-allow-headers": ", ".join(allow_headers),
        }

        if opts["allow_credentials"]:
            headers["access-control-allow-credentials"] = "true"

        if opts.get("max_age") is not None:
            headers["access-control-max-age"] = str(int(opts["max_age"]))

        return headers

    def _build_cors_headers_for_response(
        self, *, origin: Optional[str], opts: dict[str, Any]
    ) -> list[tuple[bytes, bytes]]:
        if not origin:
            return []

        # If "*" configured but credentials allowed: echo Origin instead.
        allow_origin_value = "*"
        if opts["allow_credentials"] or ("*" not in opts["allow_origins"]):
            allow_origin_value = origin

        headers: list[tuple[bytes, bytes]] = [
            (b"access-control-allow-origin", allow_origin_value.encode("latin1")),
            _VARY_ORIGIN,
        ]
        if opts["allow_credentials"]:
            headers.append((b"access-control-allow-credentials", b"true"))
        expose = opts.get("expose_headers") or []
        if expose:
            headers.append(
                (b"access-control-expose-headers", ", ".join(expose).encode("latin1"))
            )
        return headers

    def _handle_preflight(
        self, scope, req: "Request", origin: str, cors_opts: dict
    ) -> "Response":
        acr_method = self._get_header(scope, "access-control-request-method")
        acr_headers = self._get_header(scope, "access-control-request-headers")

        if (
            acr_method
            and cors_opts["allow_methods"]
            and acr_method.upper() not in cors_opts["allow_methods"]
        ):
            return req.res.json(
                {"status": "error", "message": "Preflight method not allowed"}
            ).status(HttpStatus.METHOD_NOT_ALLOWED)

        headers = self._build_cors_headers_for_preflight(
            origin=origin,
            request_headers=acr_headers,
            opts=cors_opts,
        )
        return req.res.no_content().set_headers(headers)

    def _wrap_vary_send(self, send):
        """Adds ``Vary: Origin`` to the response's start message."""

        async def vary_send(event):
            if event.get("type") == "http.response.start":
                event = {**event, "headers": [*event.get("headers", []), _VARY_ORIGIN]}
            await send(event)

        return vary_send

    def _wrap_cors_send(self, send, origin: str, cors_opts: dict):
        cors_headers = self._build_cors_headers_for_response(
            origin=origin, opts=cors_opts
        )

        async def cors_send(event):
            if event.get("type") == "http.response.start":
                headers = event.get("headers", [])
                event = {**event, "headers": headers + cors_headers}
            await send(event)

        return cors_send
