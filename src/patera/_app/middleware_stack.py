"""
Registers middleware classes in their order and builds the middleware
chain around the application.

Part of the Patera application object; see ``patera.patera.Patera``.
"""

# mypy: check-untyped-defs = True
from __future__ import annotations

import itertools
from dataclasses import dataclass
from typing import (
    Type,
    cast,
)


from ..middleware import AppCallableType, MiddlewareBase, _check_position
from ..cors.cors_mw import CORSMiddleware

from ._base import AppPart


@dataclass(frozen=True)
class MiddlewarePlacement:
    """Where a registered middleware goes in the chain, and who said so."""

    order: int | None
    before: type | None
    after: type | None
    source: str
    sequence: int

    def describe(self) -> str:
        if self.before is not None:
            return f"before {self.before.__name__}, {self.source}"
        if self.after is not None:
            return f"after {self.after.__name__}, {self.source}"
        return f"order {self.order}, {self.source}"


class MiddlewareStack(AppPart):
    """
    Registers middleware classes in their order and builds the middleware
    chain around the application.

    Method bodies work on the application (``app``) and call its methods,
    so a Patera subclass that overrides one of them is still honoured.
    """

    __slots__ = ("_sequence",)

    def __init__(self, app) -> None:
        super().__init__(app)
        self._sequence = itertools.count()

    def enable_cors(self) -> None:
        app = self._app
        cors_enabled: bool = app._configs.CORS_ENABLED

        if not cors_enabled:
            return

        app.register_middleware(CORSMiddleware)

    def register_middleware(
        self,
        middleware_class: Type[MiddlewareBase],
        *,
        order: int | None = None,
        before: Type[MiddlewareBase] | None = None,
        after: Type[MiddlewareBase] | None = None,
    ) -> None:
        """
        Registers a middleware class with the application.

        Middleware instances are not created immediately. They are instantiated
        only when the HTTP application is built.

        This allows extensions to register middleware during app initialization
        without forcing the HTTP app to build in CLI mode.

        The position comes from ``order``, ``before`` or ``after`` given here,
        else from the ``@middleware`` decorator, else from the class's
        framework order (``_order_``). Two middleware with the same order up
        to 0 (the framework's range) raise ValueError; middleware with the
        same positive order run in registration order.
        """
        app = self._app
        if app._is_built:
            raise RuntimeError(
                f"Cannot register middleware {middleware_class.__name__!r} "
                "after the application has already been built."
            )

        if middleware_class in app._middleware_classes.values():
            return

        if not getattr(middleware_class, "_middleware", False):
            return

        if getattr(middleware_class, "_ignore", False):
            return

        _check_position(order, before, after)
        for target in (before, after):
            if target is middleware_class:
                raise ValueError(
                    f"Middleware {middleware_class.__name__} cannot be placed "
                    "relative to itself."
                )

        default_order = cast(int | None, getattr(middleware_class, "_order_", None))
        candidates: list[tuple[str, int | None, type | None, type | None]] = [
            ("register_middleware", order, before, after),
            (
                "@middleware",
                cast(int | None, getattr(middleware_class, "_order", None)),
                getattr(middleware_class, "_before", None),
                getattr(middleware_class, "_after", None),
            ),
            ("framework order", default_order, None, None),
        ]
        chosen = next(
            (
                candidate
                for candidate in candidates
                if any(value is not None for value in candidate[1:])
            ),
            None,
        )
        if chosen is None:
            raise ValueError(
                f"Middleware {middleware_class.__name__} has no set order. "
                "Give it order=, before= or after= in @middleware or "
                "register_middleware."
            )
        source, chosen_order, chosen_before, chosen_after = chosen

        if default_order is not None and source != "framework order":
            app.logger.warning(
                f"Middleware {middleware_class.__name__} has the framework order "
                f"{default_order}, but {source} moves it. This can break the "
                "order the framework's middleware depend on."
            )

        if chosen_order is not None and chosen_order <= 0:
            for other, placement in app._middleware_placements.items():
                if placement.order == chosen_order:
                    raise ValueError(
                        f"Middleware {middleware_class.__name__} and "
                        f"{other.__name__} both claim order {chosen_order}, "
                        "which is in the framework's range (up to 0). Give one "
                        "of them another order, or place it with before= or "
                        "after=."
                    )

        placement = MiddlewarePlacement(
            order=chosen_order,
            before=chosen_before,
            after=chosen_after,
            source=source,
            sequence=next(self._sequence),
        )
        app.logger.info(
            f"Registering middleware: {middleware_class.__name__} "
            f"({placement.describe()})"
        )
        app._middleware_classes[placement.sequence] = middleware_class
        app._middleware_placements[middleware_class] = placement

    def resolve_chain(self) -> list[Type[MiddlewareBase]]:
        """
        The registered middleware, outermost first.

        Numbered middleware are sorted by order, then by registration.
        Middleware placed before or after another class sit directly next to
        it (or to its only registered subclass), in registration order.
        Raises ValueError for a relative placement whose class is not
        registered or is ambiguous, and for a cycle.
        """
        placements = self._app._middleware_placements
        keys: dict[type, tuple[int, ...]] = {}

        def key(cls: type, visiting: tuple[type, ...]) -> tuple[int, ...]:
            if cls in keys:
                return keys[cls]
            placement = placements[cls]
            if placement.order is not None:
                result: tuple[int, ...] = (placement.order, placement.sequence)
            else:
                target = cast(type, placement.before or placement.after)
                side = "before" if placement.before is not None else "after"
                anchor = self._anchor(cls, target, side)
                if anchor in visiting:
                    cycle = " -> ".join(c.__name__ for c in (*visiting, anchor))
                    raise ValueError(f"Middleware placement has a cycle: {cycle}.")
                result = key(anchor, (*visiting, anchor)) + (
                    -1 if side == "before" else 1,
                    placement.sequence,
                )
            keys[cls] = result
            return result

        return sorted(placements, key=lambda cls: key(cls, (cls,)) + (0,))

    def _anchor(self, cls: type, target: type, side: str) -> type:
        """
        The registered class a relative placement refers to: ``target``
        itself, or its only registered subclass (an application registers
        its own subclass of ``Authentication``, for example).
        """
        placements = self._app._middleware_placements
        if target in placements:
            return target
        matches = [other for other in placements if issubclass(other, target)]
        if len(matches) == 1:
            return matches[0]
        if not matches:
            raise ValueError(
                f"Middleware {cls.__name__} is placed {side} "
                f"{target.__name__}, which is not registered."
            )
        names = ", ".join(sorted(other.__name__ for other in matches))
        raise ValueError(
            f"Middleware {cls.__name__} is placed {side} {target.__name__}, "
            f"which matches several registered middleware ({names}). "
            "Name the registered class."
        )

    def format_chain(self) -> str:
        """
        A readable list of the middleware chain, outermost first, with each
        middleware's order and where its position comes from. Logged when the
        chain is built with DEBUG on.
        """
        app = self._app
        lines = ["Middleware chain (outermost first, shown because DEBUG is on):"]
        chain = self.resolve_chain()
        if not chain:
            lines.append("  no middleware")
        width = max((len(cls.__name__) for cls in chain), default=0)
        for cls in chain:
            placement = app._middleware_placements[cls]
            number = "" if placement.order is None else str(placement.order)
            lines.append(
                f"  {number:>6}  {cls.__name__:<{width}}  {placement.describe()}"
            )
        lines.append("          -> endpoint")
        return "\n".join(lines)

    def build_chain(self) -> None:
        """
        Wraps the application's base app in all middleware and stores the
        result as the app's request handler.

        The first middleware of ``resolve_chain`` becomes the outermost layer.
        """
        app = self._app
        chain = self.resolve_chain()
        built_app: AppCallableType = app._base_app

        for middleware_class in reversed(chain):
            built_app = cast(
                AppCallableType,
                middleware_class(app, built_app),
            )
            if isinstance(built_app, CORSMiddleware):
                app._cors_middleware = built_app

        app._app = built_app
        if app._configs.DEBUG:
            app.logger.info(self.format_chain())
