"""Controller class for endpoint groups"""

from __future__ import annotations
import inspect
from typing import Any, Callable, TYPE_CHECKING, Optional, Type, TypeVar, Generic
from weakref import WeakKeyDictionary

from pydantic import BaseModel
from ..media_types import MediaType
from ..http_statuses import HttpStatus
from ..injectable import Injectable
from ..utilities import run_sync_or_async
from ..exceptions.runtime_exceptions import DuplicateRouteError
from .params import (
    HandlerParams,
    check_endpoint_params,
    check_request_hook_params,
    handler_params,
)
from .utilities import (
    _build_model,
    _content_type_matches,
    _read_payload_for_consumes,
    bind_request_values,
)

if TYPE_CHECKING:
    from ..patera import Patera, Request, Response

AppT = TypeVar("AppT", bound="Patera[Any]")
T = TypeVar("T", bound="Controller[Any]")


def _same_function(first: Callable, second: Callable) -> bool:
    """True if two (bound) callables wrap the same underlying function."""
    return getattr(first, "__func__", first) is getattr(second, "__func__", second)


# Weak keys: a handler created at runtime can still be garbage collected.
_PARAMETER_NAMES: "WeakKeyDictionary[Callable, tuple[str, ...]]" = WeakKeyDictionary()


def _parameter_names(method: Callable) -> tuple[str, ...]:
    """The parameter names of a handler, cached per function."""
    # A bound method is a new object on every access; its function is not.
    target = getattr(method, "__func__", method)
    try:
        return _PARAMETER_NAMES[target]
    except (KeyError, TypeError):
        pass
    names = tuple(inspect.signature(method).parameters)
    try:
        _PARAMETER_NAMES[target] = names
    except TypeError:  # not hashable or not weak-referenceable
        pass
    return names


def path(
    url_path: str = "/",
    open_api_spec: bool = True,
    tags: Optional[list[str]] = None,
    alias: Optional[str] = None,
) -> "Callable":
    def decorator(cls: "Type[Controller]") -> "Type[Controller]":
        setattr(cls, "_controller_path", url_path)
        setattr(cls, "_include_open_api_spec", open_api_spec)
        setattr(cls, "_open_api_tags", tags)
        setattr(cls, "_alias", alias)
        return cls

    return decorator


def _methods(obj: Any) -> list[tuple[str, Callable]]:
    """
    The callable attributes of ``obj`` by name. Properties are skipped
    without being read, so a property that needs a request (such as one
    returning current_request.user) does not fail at registration.
    """
    found: list[tuple[str, Callable]] = []
    for name in dir(obj):
        if isinstance(inspect.getattr_static(obj, name, None), property):
            continue
        value = getattr(obj, name, None)
        if value is not None and callable(value):
            found.append((name, value))
    return found


class Controller(Injectable, Generic[AppT]):
    # _controller_decorator_methods: list[Callable]

    def __init__(
        self,
        app: AppT,
        url_path: str = "/",
        open_api_spec: bool = True,
        open_api_tags: Optional[list[str]] = None,
        alias: Optional[str] = None,
    ):
        self._app = app
        self._path = url_path
        self._before_request_methods: list[Callable] = []
        self._before_request_plans: list[HandlerParams] = []
        self._after_request_methods: list[Callable] = []
        self._endpoints_map: dict[str, dict[str, str | Callable | dict]] = {}
        self._open_api_spec = open_api_spec
        self._open_api_tags = (
            open_api_tags if open_api_tags is not None else [self.__class__.__name__]
        )
        self._alias = alias
        self.get_before_request_methods()
        self.get_after_request_methods()
        self._resolve_injections()
        self._after_init_methods()

    def _after_init_methods(self):
        for _, method in _methods(self):
            after_init_handler = getattr(method, "_after_init", False)
            if after_init_handler:
                method()

    def get_endpoint_methods(self) -> dict[str, dict[str, str | Callable]]:
        """
        Returns the controller's endpoints by HTTP method and path.

        Raises DuplicateRouteError if two different methods are registered
        for the same HTTP method and path.
        """
        owner_cls: "type[Controller]|None" = self.__class__ or None
        endpoints: dict[str, dict] = {
            "GET": {},
            "POST": {},
            "PUT": {},
            "PATCH": {},
            "DELETE": {},
            "SOCKET": {},
        }
        if owner_cls is None:
            return endpoints

        for name, method in _methods(self):
            endpoint_handler = getattr(method, "_handler", None)
            if endpoint_handler:
                dev_only: bool = getattr(method, "_development", False)
                ignore: bool = getattr(method, "_ignore", False)
                if ignore or (dev_only and not self.app.get_conf("DEBUG", False)):
                    continue
                # Copy: the handler dict is shared by every instance of the
                # controller class (and every app that registers it).
                handler_info: dict[str, Any] = dict(endpoint_handler)
                if handler_info.get("tags") is not None:
                    handler_info["tags"] = [
                        *handler_info["tags"],
                        *self._open_api_tags,
                    ]
                http_method: str = handler_info.get("http_method")  # type: ignore
                if http_method.upper() == "SOCKET":
                    if handler_params(method).has_sources:
                        raise TypeError(
                            f"{owner_cls.__name__}.{name} is a WebSocket handler; "
                            "RequestBody, QueryParams and Files parameters are "
                            "only supported on HTTP handlers."
                        )
                else:
                    check_endpoint_params(method, handler_info)
                existing = endpoints[http_method.upper()].get(handler_info["path"])
                if existing is not None and _same_function(existing["method"], method):
                    # The same function reachable under a second attribute name.
                    continue
                if existing is not None:
                    raise DuplicateRouteError(
                        f"{owner_cls.__name__}: methods "
                        f"{existing['method'].__name__!r} and {name!r} are both "
                        f"registered for {http_method.upper()} "
                        f"{handler_info['path']!r}."
                    )
                endpoints[http_method.upper()][handler_info["path"]] = {
                    "method": method,
                    "base_path": self._path,
                    **handler_info,
                }
        self._endpoints_map = endpoints
        return endpoints

    def get_before_request_methods(self):
        owner_cls = self.__class__ or None
        if owner_cls is None:
            return

        for name, method in _methods(self):
            handler = getattr(method, "_before_request", None)
            if handler:
                # Fails at registration for parameters nothing would fill.
                plan = check_request_hook_params(
                    method, f"{owner_cls.__name__}.{name} (@before_request)"
                )
                self._before_request_methods.append(method)
                self._before_request_plans.append(plan)

    def get_after_request_methods(self):
        owner_cls = self.__class__ or None
        if owner_cls is None:
            return

        for _, method in _methods(self):
            handler = getattr(method, "_after_request", None)
            if handler:
                self._after_request_methods.append(method)

    @property
    def endpoints_map(self) -> dict[str, dict[str, str | Callable | dict]]:
        """Returns map of all endpoints"""
        return self._endpoints_map

    @property
    def path(self) -> str:
        """Path variable of the class"""
        return self._path

    @property
    def open_api_spec(self) -> bool:
        """If it is included in the open api specs"""
        return self._open_api_spec

    @property
    def app(self) -> AppT:
        """App object"""
        return self._app

    @property
    def alias(self) -> Optional[str]:
        """Alias for the controller, used in url_for"""
        return self._alias

    async def __call__(self, method: Callable, req: "Request") -> "Response":
        """
        Handles request method call with before and after methods.

        Route parameters are passed by name. Before-request hooks receive
        their QueryParams, Headers and Cookies parameters. After them, a
        @consumes endpoint checks the Content-Type (415) and reads the body;
        the endpoint's parameters are then built from the query string,
        headers, cookies, body and files (422 when invalid).
        """
        route_parameters = req.route_parameters
        kwargs: dict[str, Any] = {}
        if route_parameters:
            for name in _parameter_names(method):
                if name in route_parameters:
                    kwargs[name] = route_parameters[name]
        for br_method, plan in zip(
            self._before_request_methods, self._before_request_plans
        ):
            hook_values = bind_request_values(req, plan) if plan.has_sources else {}
            await run_sync_or_async(br_method, req, **hook_values)
        res: "Response" = await self._call_handler(method, req, kwargs)
        for ar_method in self._after_request_methods:
            await run_sync_or_async(ar_method, res)
        return res

    async def _call_handler(
        self, method: Callable, req: "Request", kwargs: dict[str, Any]
    ) -> "Response":
        handler_info: dict[str, Any] = getattr(method, "_handler", None) or {}
        media_type: Optional[MediaType] = handler_info.get("consumes")
        plan = handler_params(method)

        payload: Any = None
        if media_type is not None:
            incoming_ct = req.headers.get("content-type", "")
            if not _content_type_matches(incoming_ct, media_type):
                return req.response.json(
                    {
                        "status": "error",
                        "message": "Unsupported media type",
                        "data": {
                            "expected": media_type.value,
                            "received": incoming_ct or None,
                        },
                    }
                ).status(HttpStatus.UNSUPPORTED_MEDIA_TYPE)
            payload = await _read_payload_for_consumes(req, media_type)

        kwargs.update(bind_request_values(req, plan, skip=kwargs.keys()))

        if plan.reads_files and media_type is not None:
            files = await req.files()
            if plan.files_model is not None:
                values = _build_model(
                    plan.files_model, files, media_type, location="files"
                )
                for param in plan.files:
                    kwargs.setdefault(param.name, getattr(values, param.name))
            for param in plan.file_models:
                if param.name not in kwargs:
                    kwargs[param.name] = _build_model(
                        param.model, files, media_type, location="files"
                    )
            if plan.all_files is not None:
                kwargs.setdefault(
                    plan.all_files,
                    {
                        key: value if isinstance(value, list) else [value]
                        for key, value in files.items()
                    },
                )
            # With Files parameters, the body model gets the form fields only.
            payload = await req.form()

        body = plan.body
        if body is not None and media_type is not None and body.name not in kwargs:
            kwargs[body.name] = _build_model(
                body.model,
                payload,
                media_type,
                location="body",
                adapter=body.adapter,
            )

        return await run_sync_or_async(method, req, **kwargs)


class Descriptor:
    def __init__(
        self,
        status: int | HttpStatus = HttpStatus.BAD_REQUEST,
        description: Optional[str] = None,
        media_type: MediaType = MediaType.APPLICATION_JSON,
        body: Optional[Type[BaseModel]] = None,
    ):
        if isinstance(status, HttpStatus):
            status = status.value
        self._status = status
        self._description = description
        self._body = body
        self._media_type = media_type

    @property
    def status(self) -> HttpStatus | int:
        return self._status

    @property
    def description(self) -> Optional[str]:
        return self._description

    @property
    def body(self) -> Optional[Type[BaseModel]]:
        return self._body

    @property
    def media_type(self) -> MediaType:
        return self._media_type
