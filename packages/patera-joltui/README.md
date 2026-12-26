# patera-joltui

Install `patera-joltui` (or `patera[joltui]`) and import from `patera.joltui`.
Requires Python 3.13 or newer and `patera>=0.130`.

```python
from html import escape
from patera import Request, Response
from patera.controller import path
from patera.injectable import Inject
from patera.joltui import (
    ComponentGroup, JoltuiController, JoltuiGroupHandler, PateraJoltui,
    component, dispatcher, group, joltui_request,
)

@group("default")
class DefaultGroupHandler(JoltuiGroupHandler):
    @component("home-page")
    async def home_page(self, req: Request):
        return req.res.html_body("<h1>Welcome</h1>")

@group("user-group")
class UserGroupHandler(JoltuiGroupHandler):
    @component("user-page")
    async def user_page(self, req: Request):
        data = joltui_request(req)
        user_id = escape(str(data.route_parameters["user_id"]))
        return req.res.html_body(f"<h1>User {user_id}</h1>")

class JoltuiInterface(PateraJoltui):
    default_group: ComponentGroup[DefaultGroupHandler]
    user_group: ComponentGroup[UserGroupHandler]

@path("/joltui")
class JoltuiComponentsController(JoltuiController):
    joltui: Inject[JoltuiInterface]

    @dispatcher("/components")
    async def components(self, req: Request) -> Response:
        return await self.joltui.dispatch(req)
```

`JoltuiInterface` is an injectable extension; the application owns the endpoint.
`@dispatcher` registers the `POST` route of a `JoltuiController` subclass that
receives the component requests, in place of `@post`: bare `@dispatcher`
serves the controller's path, `@dispatcher("/components")` a path below it. The
route stays out of OpenAPI unless `open_api_spec=True`. It calls
`dispatch(req)` on the controller's single injected `PateraJoltui` attribute
and returns its response. A controller has one `@dispatcher` endpoint; its
other endpoints are ordinary and keep their usual decorators. A
`JoltuiController` with no injected interface, or several, fails at build.
Injecting the interface creates its app-wide instance; the controller registers
the dispatch middleware. Set JoltUI's `serverComponentsUrl` to the endpoint's
URL (here `/joltui/components`, including Patera's `URL_PREFIX`, if configured).

The controller's `@before_request`/`@after_request` hooks run around
`dispatch`. Put `@login_required()`, `@role_required()`, `@transactional`,
`@cors` and `@no_cors` on groups or components. They are not supported on the
`@dispatcher` endpoint or on the `JoltuiController`: it would be ambiguous
whether they guard the component request or the component, so the application
refuses to build. A second `@dispatcher`, another route decorator on it, or one outside a
`JoltuiController` also fails at build. Calling `dispatch` anywhere but the
`@dispatcher` endpoint raises `RuntimeError`.

Upgrading: the auto-registered controller and `JoltuiConfig.COMPONENTS_PATH`
were removed. Add the controller above with your previous URL and delete the
setting (configuring it raises an error).

JoltUI sends a JSON POST containing `tagName`, `groupName`, `routeParameters`,
`queryParameters`, and `attributes`. Omitted/null groups default to `default`;
omitted/null parameter mappings default to empty dictionaries. Tags are
trimmed and lowercased, while group names remain case-sensitive.

Handlers receive the original Patera `Request`, retaining cookies, sessions,
headers, request context, and response helpers. `joltui_request(req)` provides
validated frontend metadata as `tag_name`, `group_name`, `route_parameters`,
`query_parameters`, and `attributes`. HTTP URL parameters stay unchanged;
frontend route parameters are accessed through this metadata. The original
JSON is also available through `await req.json()`.

Always return a Patera `Response` with content type `text/html` (for example,
`req.res.html_body(markup)` or `await req.res.html("user.html", ...)`).
Plain strings and non-HTML responses are rejected. Sync handlers are supported too.
Malformed requests return 400; unknown groups/components return 404. Handler
exceptions follow Patera's normal exception pipeline, including 401/403.

Groups are app-scoped and support `Inject[T]` dependencies. Do not store
per-request data on group instances. Inherited component methods are exposed;
overriding a method without `@component` removes its registration. Duplicate
group names or component tags fail at initialization. Only decorated methods
in explicitly declared groups are callable. Interface annotations may be
inherited, overridden, or removed with a non-ComponentGroup annotation.

Group handlers are Patera controllers. Use the normal controller and endpoint
decorators, including group/endpoint `@login_required()` and `@role_required()`,
`@after_init`, `@before_request`, `@after_request`, `@consumes`, `@produces`,
`@cors`, `@no_cors`, `@max_content_length`, `@ignore`, and `@development`.
Authentication decorators require the application's usual authentication
middleware. For example:

```python
from patera.auth import login_required, role_required
from patera.controller import after_request, produces
from patera import MediaType

@group("user-group")
@login_required()
class UserGroupHandler(JoltuiGroupHandler):
    @after_request
    def prevent_caching(self, res):
        res.set_header("Cache-Control", "no-store")

    @component("user-page")
    @role_required("admin")
    @produces(MediaType.TEXT_HTML)
    async def user_page(self, req: Request):
        return req.res.html_body("<h1>Users</h1>")
```

Component selection runs in a middleware before CORS, database, authentication,
and application middleware. They see the selected bound component as `req.route_handler` and
its group as `current_request.controller`; `req.endpoint` remains the component
endpoint. Normal controller hooks run once;
after-request hooks receive the handler's HTML `Response`.
Successful component responses must be HTML. Error responses (status 400 or
higher), including `@consumes`' JSON 415 response and lifecycle-generated errors,
retain their normal media type and status instead of being rejected as non-HTML.
Decorators such as `@produces` that operate on a response expect handlers to
return a `Response`, just as on ordinary endpoints. `@consumes` validates the
original JSON envelope, not just its `attributes` field.

Response caching defaults to GET/HEAD. To cache a read-only component RPC,
explicitly use `@cache("PUBLIC_CACHE", methods=("POST",))`; the default key
includes the complete body digest, including group, tag and route parameters.
Use a callable cache key for additional header-dependent variations.

All components of an interface share its HTTP POST URL: `@path`/HTTP method
decorators on groups do not create additional component URLs, and WebSocket
transport is not provided. OpenAPI metadata can be attached, but individual RPC components
are not separate OpenAPI routes. OPTIONS preflights have no component body,
so they use the global CORS policy; configure it to permit
the frontend. Component CORS overrides apply to actual POST responses.

The application's body limit protects JSON envelope parsing. Component
`@max_content_length` limits are additionally enforced after selection and
cannot bypass that initial envelope limit. Frontend metadata is client input,
not an authorization source. Escape values inserted into raw HTML, or use
your application's templates.


Handlers may declare an optional third argument annotated
`RequestBody[Model]` (from `patera.controller`) with any Pydantic model. The extension validates the full JSON body into that model automatically;
`@consumes` is not required. Model validation failures return 422 before the
handler runs. Authentication and controller before-request hooks run first.

```python
from pydantic import BaseModel, Field
from patera import Response
from patera.controller import RequestBody

class UserRoute(BaseModel):
    user_id: int

class UserPageBody(BaseModel):
    route_parameters: UserRoute = Field(alias="routeParameters")
    # tagName and groupName need not be declared in a custom model.
    # Pydantic's default extra="ignore" ignores undeclared envelope fields.

@group("user-group")
class UserGroupHandler(JoltuiGroupHandler):
    @component("user-page")
    async def user_page(
        self, req: Request, body: RequestBody[UserPageBody]
    ) -> Response:
        return req.res.html_body(f"<h1>User {body.route_parameters.user_id}</h1>")
```

For example, the request body is:

```json
{"tagName": "user-page", "groupName": "user-group", "routeParameters": {"user_id": "42"}}
```

`body.route_parameters.user_id` is validated and converted to the integer 42.
The original `Request` and its JSON body remain available. Use
`RequestBody[JoltuiRequest]` as the third argument if its standard fields suffice, or define your own model
with nested models and aliases as above. `JoltuiRequest.tag_name` defaults to
`None` and `group_name` to `"default"`, so neither field is required when
constructing the model. The actual RPC envelope still requires `tagName` to
select the handler; `groupName` may be omitted to select the default group.
Custom models receive the original body and follow their own Pydantic defaults,
coercion, extra-field policy, and validators.
