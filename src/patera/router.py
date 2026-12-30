"""
Router class for application routing. Uses Wrkzeug under the hood.
"""

from typing import Callable, Any, Mapping
from werkzeug.exceptions import MethodNotAllowed, NotFound
from werkzeug.routing import Map, Rule

from .exceptions.runtime_exceptions import DuplicateRouteError


class Router:
    """
    A Router class that leverages Werkzeug’s Map/Rule system.
    """

    def __init__(self, strict_slashes: bool = False):
        self.url_map = Map(strict_slashes=strict_slashes)
        # endpoint_name -> function
        self.endpoints: dict[str, Callable] = {}
        # (path, method) -> (function, endpoint_name), to detect duplicates
        self._rules: dict[tuple[str, str], tuple[Callable, str]] = {}
        # function -> the URL rule it was first registered under
        self._paths: dict[Callable, str] = {}
        # (path, method) -> function, for paths without parameters. Werkzeug
        # prefers such a rule over any rule with parameters, so a request for
        # exactly this path needs no matching.
        self._exact: dict[tuple[str, str], Callable] = {}

    def add_route(
        self, path: str, endpoint: Callable, methods: list[str], endpoint_name: str
    ):
        """
        Registers a route by creating a Rule in the internal Map.

        Raises ValueError for a duplicate endpoint name, and
        DuplicateRouteError when a different handler already serves the
        same method and path. The same handler may be registered under
        several endpoint names (controller aliases).
        """
        if endpoint_name in self.endpoints:
            raise ValueError(f"Duplicate endpoint name registered: {endpoint_name}")
        for method in methods:
            existing = self._rules.get((path, method))
            # The same handler may be registered under several names
            # (controller aliases); a different handler is a conflict.
            if existing is not None and existing[0] != endpoint:
                raise DuplicateRouteError(
                    f"Route {method} {path!r} is registered by both "
                    f"{existing[1]!r} and {endpoint_name!r}."
                )
            self._rules.setdefault((path, method), (endpoint, endpoint_name))
        # Store the endpoint function:
        self.endpoints[endpoint_name] = endpoint
        self._paths.setdefault(endpoint, path)
        # Add a single Rule that handles the specified methods
        rule = Rule(path, endpoint=endpoint_name, methods=methods)
        self.url_map.add(rule)
        # Werkzeug merges repeated slashes, so it has to see those paths.
        if "<" not in path and "//" not in path:
            for method in rule.methods or ():  # with HEAD, for a GET rule
                self._exact.setdefault((path, method), endpoint)

    def copy(self) -> "Router":
        """Copy registrations without copying bound controllers or the app."""
        router = Router(self.url_map.strict_slashes)
        router.url_map = Map(
            [rule.empty() for rule in self.url_map.iter_rules()],
            strict_slashes=self.url_map.strict_slashes,
            converters=self.url_map.converters,
        )
        router.endpoints = self.endpoints.copy()
        router._rules = self._rules.copy()
        router._paths = self._paths.copy()
        router._exact = self._exact.copy()
        return router

    def path_of(self, endpoint: Callable) -> str | None:
        """The URL rule of a registered endpoint, e.g. ``/items/<item_id>``."""
        try:
            return self._paths.get(endpoint)
        except TypeError:  # an unhashable callable was never registered
            return None

    def match(
        self, path: str, method: str
    ) -> tuple[Callable | None, Mapping[str, Any]]:
        """
        Matches the path and method against the routing map and returns
        (endpoint_function, path_variables_dict).

        Raises Werkzeug's NotFound, MethodNotAllowed or RequestRedirect when
        nothing matches, only other methods match, or a trailing-slash
        redirect is needed.
        """
        try:
            return self._match(path, method)
        except NotFound:
            if self.url_map.strict_slashes or path == "/":
                raise
            # Werkzeug matches "/x" against a "/x/" rule (and vice versa) when
            # strict slashes are off, but only for allowed methods; other
            # methods yield NotFound instead of MethodNotAllowed. Check the
            # alternative form so the correct 405 (and automatic OPTIONS) work.
            alternative = path[:-1] if path.endswith("/") else path + "/"
            try:
                self._match(alternative, method)
            except MethodNotAllowed:
                raise
            except Exception:
                pass
            raise

    def _match(
        self, path: str, method: str
    ) -> tuple[Callable | None, Mapping[str, Any]]:
        exact = self._exact.get((path, method))
        if exact is not None:
            return exact, {}
        adapter = self.url_map.bind("", path_info=path)
        endpoint_name, kwargs = adapter.match(method=method)
        endpoint = self.endpoints.get(endpoint_name)
        return endpoint, kwargs
