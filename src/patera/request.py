# request.py
# pylint: disable=C0116

from __future__ import annotations

import json
import base64
from io import BytesIO
from http.cookies import CookieError, SimpleCookie
from urllib.parse import parse_qs
from typing import Callable, Any, TYPE_CHECKING, Mapping, Optional, TypeVar, cast

import python_multipart as pm
from python_multipart.exceptions import FormParserError
from pydantic import BaseModel, ValidationError
from pydantic_core import core_schema

from .response import Response
from .ctx import current_request, CurrentContextProxy
from .exceptions.http_exceptions import (
    InvalidRequestBody,
    RequestBodyTooLarge,
    RequestValidationError,
)
from .exceptions.runtime_exceptions import ClientDisconnected

if TYPE_CHECKING:
    from ._app.http import RoutingOutcome
    from .patera import Patera


def add_multi_value(target: dict[str, Any], key: str, value: Any) -> None:
    """
    Adds a value to a dictionary while preserving repeated keys.

    First value:
        target["attachment"] = file1

    Second value with same key:
        target["attachment"] = [file1, file2]

    Third value with same key:
        target["attachment"] = [file1, file2, file3]
    """
    if key not in target:
        target[key] = value
        return

    if not isinstance(target[key], list):
        target[key] = [target[key]]

    target[key].append(value)


class UploadedFile:
    """
    Wrapper around an in-memory/temporary file.
    """

    def __init__(self, filename: str, content: bytes, content_type: str):
        self.filename = filename
        self.content_type = content_type or "application/octet-stream"
        self._content = content
        self._stream = BytesIO(content)

    def read(self, size: Optional[int] = -1) -> bytes:
        """
        Reads like a file: from the current position, up to ``size`` bytes
        (everything that is left without a size), and moves the position on.
        An empty result means the end was reached, so chunked readers such as
        shutil.copyfileobj() work. Use seek(0) to read again from the start.
        """
        if size is None or size < 0:
            return self._stream.read()

        return self._stream.read(size)

    def tell(self) -> int:
        return self._stream.tell()

    def seek(self, pos: int, whence: int = 0) -> int:
        return self._stream.seek(pos, whence)

    def save(self, path: str) -> None:
        with open(path, "wb") as f:
            self.seek(0)
            f.write(self._stream.read())

    @property
    def size(self) -> int:
        cur = self._stream.tell()
        self._stream.seek(0, 2)
        sz = self._stream.tell()
        self._stream.seek(cur)

        return sz

    @property
    def stream(self) -> BytesIO:
        return self._stream

    def get_stream(self) -> BytesIO:
        return BytesIO(self._content)

    def __repr__(self) -> str:
        return (
            f"<UploadedFile filename={self.filename!r} "
            f"size={self.size} content_type={self.content_type!r}>"
        )

    @staticmethod
    def _from_mapping(data: Mapping[str, Any]) -> "UploadedFile":
        if "filename" not in data:
            raise ValueError("UploadedFile requires 'filename'")

        filename = data["filename"]
        content_type = data.get("content_type", "application/octet-stream")

        if "content" not in data:
            raise ValueError("UploadedFile requires 'content' (bytes)")

        content = data["content"]

        if isinstance(content, (bytes, bytearray)):
            content_bytes = bytes(content)
        elif isinstance(content, memoryview):
            content_bytes = content.tobytes()
        elif isinstance(content, str):
            try:
                content_bytes = base64.b64decode(content, validate=True)
            except Exception as e:
                raise ValueError("Invalid base64 for UploadedFile.content") from e
        else:
            raise TypeError(
                "UploadedFile.content must be bytes/bytearray/memoryview or base64 str"
            )

        if not isinstance(filename, str):
            raise TypeError("UploadedFile.filename must be a string")

        if not isinstance(content_type, str):
            raise TypeError("UploadedFile.content_type must be a string")

        return UploadedFile(
            filename=filename,
            content=content_bytes,
            content_type=content_type,
        )

    @classmethod
    def __get_pydantic_core_schema__(
        cls,
        source_type: Any,
        handler: Any,
    ) -> core_schema.CoreSchema:
        def validate(v: Any) -> "UploadedFile":
            # ValueError, not TypeError: Pydantic reports it as a validation
            # error (422 for client input) instead of letting it escape.
            try:
                return convert(v)
            except TypeError as exc:
                raise ValueError(str(exc)) from exc

        def convert(v: Any) -> "UploadedFile":
            if isinstance(v, UploadedFile):
                return v

            if isinstance(v, list):
                raise ValueError("Expected one uploaded file, got several")

            if isinstance(v, Mapping):
                return cls._from_mapping(v)

            if isinstance(v, tuple):
                if len(v) == 2:
                    filename, content = v
                    return cls._from_mapping(
                        {
                            "filename": filename,
                            "content": content,
                        }
                    )

                if len(v) == 3:
                    filename, content, content_type = v
                    return cls._from_mapping(
                        {
                            "filename": filename,
                            "content": content,
                            "content_type": content_type,
                        }
                    )

                raise ValueError(
                    "UploadedFile tuple input must be "
                    "(filename, content) or "
                    "(filename, content, content_type)"
                )

            raise TypeError("Value is not a valid UploadedFile input")

        def serialize(v: "UploadedFile") -> dict[str, Any]:
            return {
                "filename": v.filename,
                "content_type": v.content_type,
                "size": v.size,
            }

        return core_schema.no_info_plain_validator_function(
            validate,
            serialization=core_schema.plain_serializer_function_ser_schema(
                serialize,
                info_arg=False,
                return_schema=core_schema.dict_schema(),
            ),
        )

    @classmethod
    def __get_pydantic_json_schema__(
        cls,
        core_schema: core_schema.CoreSchema,
        handler: Any,
    ) -> dict[str, Any]:
        # A request (validation) receives a file; a response (serialization)
        # sends its metadata.
        if getattr(handler, "mode", "validation") == "validation":
            return {"type": "string", "format": "binary"}
        return {
            "type": "object",
            "title": "UploadedFile",
            "properties": {
                "filename": {"type": "string"},
                "content_type": {"type": "string"},
                "size": {"type": "integer"},
            },
            "required": ["filename"],
            "additionalProperties": True,
            "description": "In-memory uploaded file serialized as metadata by default.",
        }


def _decode_part_name(value: Any) -> str:
    """
    Field and file names of a multipart part. Browsers send them as UTF-8;
    Latin-1 is the fallback for bytes that are not valid UTF-8.
    """
    if not isinstance(value, bytes):
        return value
    try:
        return value.decode("utf-8")
    except UnicodeDecodeError:
        return value.decode("latin1")


_NO_LIMIT_SET: Any = object()

ModelT = TypeVar("ModelT", bound=BaseModel)


class _SentState:
    """What a request has already sent."""

    __slots__ = ("response_started",)

    def __init__(self) -> None:
        self.response_started = False


class Request:
    """
    ASGI-style request adapter that lazy-parses JSON, form, and multipart.
    """

    def __init__(
        self,
        scope: dict,
        receive: Callable[..., Any],
        send: Callable[..., Any],
        app: "Patera",
        route_parameters: dict,
        route_handler: Callable,
    ):
        self._app = app
        self.scope = scope
        self._receive = receive
        self._sent = _SentState()
        self._send: Callable = self._tracking_send(send)

        self._body: bytes | None = None
        self._json: Any = None
        self._form: dict[str, Any] | None = None
        self._files: dict[str, Any] | None = None

        self._route_parameters = route_parameters
        self._route_handler = route_handler
        self._endpoint = route_handler
        # An endpoint's @max_content_length overrides the app-wide setting.
        endpoint_limit = getattr(route_handler, "_max_content_length", _NO_LIMIT_SET)
        self._max_content_length: Optional[int] = (
            app.get_conf("MAX_CONTENT_LENGTH", None)
            if endpoint_limit is _NO_LIMIT_SET
            else endpoint_limit
        )
        self._response: Response[Any] = app.response_class(app, self)
        # Set for OPTIONS requests to routes without an explicit OPTIONS
        # handler; holds the methods allowed on the route.
        self.automatic_options: Optional[list[str]] = None
        #: False when no route matched (404, 405, a trailing-slash redirect).
        #: Only middleware with ``run_on_unmatched = True`` sees such a
        #: request; its ``route_handler`` must not be read.
        self.route_matched: bool = True
        #: True for a static resource (the static files controller).
        #: Only middleware with ``run_on_static = True`` sees such a request.
        self.static_resource: bool = False
        #: Why no route matched, set by the dispatcher (None when one did).
        self.routing_outcome: Optional["RoutingOutcome"] = None
        self._finish_callbacks: list[Callable[[Optional[BaseException]], Any]] = []

    def _tracking_send(self, send: Callable[..., Any]) -> Callable[..., Any]:
        """Wraps the ASGI send channel to note when the response has started."""

        # Not self: the request holds this function, so that would be a cycle.
        sent = self._sent

        async def tracking_send(message: dict) -> None:
            if message.get("type") == "http.response.start":
                sent.response_started = True
            await send(message)

        return tracking_send

    @property
    def response_started(self) -> bool:
        """
        True once the response's status and headers have been sent. After
        that, an error can no longer be answered with an error response.
        """
        return self._sent.response_started

    @property
    def route_handler(self) -> Callable:
        """
        The handler middleware inspects for its decorators (authentication,
        transactions, CORS): the matched endpoint, unless a dispatch
        middleware selected another handler for the request, as patera-joltui
        does for a component. Raises RuntimeError when no route matched
        (check ``route_matched`` first in middleware that sets
        ``run_on_unmatched``).
        """
        if not self.route_matched:
            raise RuntimeError(
                f"No route matched {self.method} {self.path}, so the request "
                "has no route handler. Check req.route_matched first."
            )
        return self._route_handler

    @property
    def endpoint(self) -> Callable:
        """
        The endpoint method of the matched route: the method the application
        calls. A dispatch middleware may change ``route_handler``, never this.
        Raises RuntimeError when no route matched.
        """
        if not self.route_matched:
            raise RuntimeError(
                f"No route matched {self.method} {self.path}, so the request "
                "has no endpoint. Check req.route_matched first."
            )
        return self._endpoint

    @property
    def route_parameters(self) -> dict:
        return self._route_parameters

    @route_parameters.setter
    def route_parameters(self, rp: dict) -> None:
        self._route_parameters = rp

    def add_route_parameters(
        self, route_parameters: dict[str, str | int | float]
    ) -> None:
        self._route_parameters.update(route_parameters)

    def add_route_parameter(self, key: str, value: str | int | float) -> None:
        self._route_parameters.update({key: value})

    @property
    def method(self) -> str:
        return self.scope.get("method", "").upper()

    @property
    def path(self) -> str:
        return self.scope.get("path", "/")

    @property
    def query_string(self) -> str:
        # Query strings are percent-encoded ASCII; stray raw bytes must not
        # fail the request.
        return self.scope.get("query_string", b"").decode("utf-8", "replace")

    @property
    def headers(self) -> dict[str, str]:
        """
        Request headers by lower-case name. A header sent several times is
        combined into one comma-separated value, as RFC 9110 allows; repeated
        Cookie headers are joined with "; ". Use header_list() for the
        separate values.
        """
        combined: dict[str, str] = {}
        for raw_key, raw_value in self.scope.get("headers", []):
            key = raw_key.decode("latin1").lower()
            value = raw_value.decode("latin1")
            if key in combined:
                separator = "; " if key == "cookie" else ", "
                combined[key] = f"{combined[key]}{separator}{value}"
            else:
                combined[key] = value
        return combined

    def header_list(self, name: str) -> list[str]:
        """Every value of a header, in the order received."""
        target = name.lower().encode("latin1")
        return [
            value.decode("latin1")
            for key, value in self.scope.get("headers", [])
            if key.lower() == target
        ]

    @property
    def cookies(self) -> dict[str, str]:
        """
        Cookies sent with the request, by name. Malformed cookie pairs are
        skipped rather than failing the request.
        """
        result: dict[str, str] = {}
        for header in self.header_list("cookie"):
            for pair in header.split(";"):
                if not pair.strip():
                    continue
                jar = SimpleCookie()
                try:
                    jar.load(pair.strip())
                except CookieError:
                    continue
                for name, morsel in jar.items():
                    result[name] = morsel.value
        return result

    def _parsed_query(self) -> dict[str, list[str]]:
        qs = self.scope.get("query_string", b"")
        return parse_qs(qs.decode("utf-8", "replace"), keep_blank_values=True)

    @property
    def query_parameters(self) -> dict[str, Any]:
        """
        Query parameters by name. A parameter given once is a string, one
        given several times a list; blank values are kept as "". Use
        query_list() to always get a list.
        """
        return {
            key: values if len(values) > 1 else values[0]
            for key, values in self._parsed_query().items()
        }

    def query_list(self, name: str) -> list[str]:
        """Every value of a query parameter (an empty list if absent)."""
        return list(self._parsed_query().get(name, []))

    def validate(self, model: type[ModelT], data: Any) -> ModelT:
        """
        Validates data the client sent, which the handler assembles itself
        (route values combined into one model, say), with a Pydantic model:

            span = req.validate(Range, {"start": start, "end": end})

        Bodies, query strings, files, headers and cookies are better declared
        as RequestBody, QueryParams, Files, Headers and Cookies handler
        parameters. Invalid data raises
        RequestValidationError, answered with 422 like an invalid body. A ValidationError raised any other way is the
        server's own data failing and is answered with 500.
        """
        try:
            return model.model_validate(data)
        except ValidationError as exc:
            raise RequestValidationError(exc) from exc

    @property
    def user(self) -> Any:
        return current_request.user

    @property
    def roles(self) -> Optional[list[Any]]:
        return current_request.roles

    @property
    def app(self) -> "Patera":
        return self._app

    def set_user(self, user: Any) -> None:
        current_request.user = user

    def set_roles(self, roles: list[Any]) -> None:
        current_request.roles = roles

    def remove_user(self) -> None:
        current_request.user = None

    @property
    def max_content_length(self) -> Optional[int]:
        """
        Largest body, in bytes, this request may send; None means no limit.

        Defaults to the MAX_CONTENT_LENGTH setting. A middleware or a
        before-request hook can raise or lower it for one request, for
        example on an upload endpoint, before the body is read.
        """
        return self._max_content_length

    @max_content_length.setter
    def max_content_length(self, value: Optional[int]) -> None:
        if value is not None and value < 0:
            raise ValueError("max_content_length must be None or >= 0")
        self._max_content_length = value

    async def body(self) -> bytes:
        """
        Reads and returns the whole request body.

        Raises RequestBodyTooLarge (413) when the declared Content-Length or
        the bytes actually received exceed ``max_content_length``. The
        declared length is checked first, so an oversized upload is refused
        before it is read.
        """
        if self._body is not None:
            return self._body

        limit = self._max_content_length
        if limit is not None:
            declared = self.headers.get("content-length")
            if declared is not None and declared.strip().isdigit():
                if int(declared) > limit:
                    raise RequestBodyTooLarge(limit)

        parts: list[bytes] = []
        received = 0

        while True:
            msg = await self._receive()

            if msg["type"] == "http.request":
                chunk = msg.get("body", b"")
                received += len(chunk)
                if limit is not None and received > limit:
                    raise RequestBodyTooLarge(limit)
                parts.append(chunk)

                if not msg.get("more_body", False):
                    break
            elif msg["type"] == "http.disconnect":
                # The client went away before the body was complete: what
                # arrived must not be handled as if it were the whole body.
                raise ClientDisconnected(
                    f"Client disconnected after {received} bytes of the request body"
                )

        self._body = b"".join(parts)

        return self._body

    async def json(self) -> Any:
        """
        Parses the body as JSON and caches the result.

        Returns None for an empty body. Malformed JSON raises
        InvalidRequestBody (400); a body over ``max_content_length`` raises
        RequestBodyTooLarge (413).
        """
        if self._json is not None:
            return self._json

        raw = await self.body()

        if not raw:
            return None

        try:
            self._json = json.loads(raw)
        except (json.JSONDecodeError, UnicodeDecodeError) as exc:
            raise InvalidRequestBody(
                "Malformed JSON body",
                data={"detail": str(exc)},
            ) from exc

        return self._json

    async def form(self) -> dict[str, Any]:
        if self._form is not None:
            return self._form

        ct = self.headers.get("content-type", "")

        if "multipart/form-data" in ct:
            self._form, self._files = await self._parse_multipart(ct)
        elif "application/x-www-form-urlencoded" in ct:
            raw = await self.body()
            try:
                decoded = raw.decode("utf-8")
            except UnicodeDecodeError as exc:
                raise InvalidRequestBody(
                    "Malformed form body", data={"detail": str(exc)}
                ) from exc
            # Blank fields are kept as "", as they are for multipart forms.
            parsed = parse_qs(decoded, keep_blank_values=True)

            self._form = {
                key: values if len(values) > 1 else values[0]
                for key, values in parsed.items()
            }
            self._files = {}
        else:
            self._form = {}
            self._files = {}

        return self._form

    async def form_list(self, name: str) -> list[Any]:
        """Every value of a form field (an empty list if absent)."""
        value = (await self.form()).get(name)
        if value is None:
            return []
        return list(value) if isinstance(value, list) else [value]

    async def files(self) -> dict[str, UploadedFile | list[UploadedFile]]:
        if self._files is None:
            await self.form()

        return self._files or {}

    async def form_and_files(self) -> dict[str, Any]:
        form_data = await self.form()
        files = await self.files()

        result = dict(form_data)

        for key, value in files.items():
            if key in result:
                add_multi_value(result, key, value)
            else:
                result[key] = value

        return result

    async def send(self, message: dict) -> None:
        return await self._send(message)

    def on_finish(self, callback: Callable[[Optional[BaseException]], Any]) -> None:
        """
        Registers ``callback(exc)`` to run once the request is finished: its
        response has been sent completely, it failed, or the client left.

        ``exc`` is the exception that ended the request without a complete
        answer (raised to the server, or a client disconnect), and None
        otherwise. Callbacks run in the request's task, in registration
        order, after the middleware chain has returned, so work done while a
        response is streamed happens before them. They must be synchronous
        and quick; one that raises is logged and skipped. The response's
        ``body`` is no longer available to them.
        """
        self._finish_callbacks.append(callback)

    def wrap_send(
        self, wrapper: Callable[[Callable[..., Any]], Callable[..., Any]]
    ) -> None:
        """
        Wraps the request's ASGI send channel: ``wrapper(send)`` returns the
        new channel, which receives every message the response sends.

        Middleware uses this to change response messages (CORS adds its
        headers to the start message) or to observe them (the status code,
        the end of the body). Wrappers installed later see each message first.
        """
        self._send = wrapper(self._send)

    async def receive(self) -> dict:
        return await self._receive()

    async def accept(self) -> None:
        await self._send({"type": "websocket.accept"})

    async def _parse_multipart(
        self, content_type: str
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        # The body is parsed as received: python-multipart reads part header
        # names case-insensitively, and file content is never touched.
        stream = BytesIO(await self.body())

        form_data: dict[str, Any] = {}
        files: dict[str, Any] = {}

        def on_field(field: Any) -> None:
            name = getattr(field, "field_name", None)

            if name is None:
                return

            value = getattr(field, "value", None)
            name = _decode_part_name(name)

            if isinstance(value, bytes):
                value = value.decode("utf-8", "replace")

            add_multi_value(form_data, name, cast(str, value))

        def on_file(f: Any) -> None:
            raw_name = getattr(f, "field_name", None)

            if raw_name is None:
                return

            raw_filename = getattr(f, "file_name", b"") or b""

            name = _decode_part_name(raw_name)
            filename = _decode_part_name(raw_filename)

            fileobj = f.file_object
            fileobj.seek(0)
            content = fileobj.read()

            # python-multipart exposes the part's Content-Type as
            # File.content_type (bytes or str depending on the version).
            part_content_type = getattr(f, "content_type", None)
            if isinstance(part_content_type, bytes):
                part_content_type = part_content_type.decode("latin1")
            part_content_type = part_content_type or "application/octet-stream"

            uploaded_file = UploadedFile(
                filename=filename,
                content=content,
                content_type=part_content_type,
            )

            add_multi_value(files, name, uploaded_file)

        try:
            pm.parse_form(
                headers={
                    "Content-Type": content_type.encode(),
                    "content-type": content_type.encode(),
                },
                input_stream=stream,
                on_field=on_field,
                on_file=on_file,
            )
        except (FormParserError, ValueError) as exc:
            # A missing or wrong boundary, or a broken part, is the client's
            # error.
            raise InvalidRequestBody(
                "Malformed multipart body", data={"detail": str(exc)}
            ) from exc

        return form_data, files

    async def get_data(self, location: str = "json") -> dict[str, Any] | None:
        if location == "json":
            return await self.json()

        if location == "form":
            return await self.form()

        if location == "files":
            return await self.files()

        if location == "form_and_files":
            return await self.form_and_files()

        if location == "query":
            return self.query_parameters

        return None

    @property
    def response(self) -> Response:
        return self._response

    @property
    def res(self) -> Response:
        return self._response

    @property
    def context(self) -> CurrentContextProxy:
        return current_request
