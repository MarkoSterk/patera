# Services and dependency injection

Application services are subclasses of `Service`. By default each service is a **singleton
per application**; a [request-scoped](#request-scoped-services) service has one instance per
request instead. Declare dependencies with `Inject[...]` on the application class, controllers,
services, middleware, exception handlers or CLI controllers: they are created on first use and
shared.

A service holds application logic. Its `init()` may add startup and shutdown methods, but it
cannot register controllers, routes, middleware, CLI controllers, exception handlers, templates,
URL aliases or request observers: that raises `RuntimeError`. A class that extends the
application itself subclasses `BaseExtension` instead (see [custom extensions](custom-extensions.md)).
Repositories are services.

```python
from typing import TYPE_CHECKING

from pydantic import BaseModel

from patera import Request, Response, Service
from patera.controller import Controller, get, path
from patera.injectable import ConfigVar, Inject

if TYPE_CHECKING:
    from app import App


class GreetingSettings(BaseModel):
    PREFIX: str = "Hello"


class Formatter(Service["App"]):
    def format(self, prefix: str, name: str) -> str:
        return f"{prefix}, {name}!"


class GreetingService(Service["App", GreetingSettings]):
    formatter: Inject[Formatter]

    def init(self) -> None:          # called after construction
        self.greeted = 0

    def greet(self, name: str) -> str:
        self.greeted += 1
        return self.formatter.format(self.configs.PREFIX, name)


@path("/greetings")
class GreetingApi(Controller["App"]):
    greetings: Inject[GreetingService]
    app_name: str = ConfigVar("APP_NAME")

    @get("/<name>")
    async def greet(self, req: Request, name: str) -> Response:
        return req.res.text(self.greetings.greet(name))
```

## How resolution works

- Dependencies are class annotations, resolved before `init()` on services and before
  `@after_init` hooks on controllers.
- An application-scoped service has one instance per application. Do not store the current
  user, request or database session on it; use a [request-scoped](#request-scoped-services)
  service or the request context for per-request state.
- Registry keys derive from class names; distinct classes with the same name collide.
- Injectable classes must accept the application as their only constructor argument. Wrap
  libraries that need other constructor arguments in a service.
- Circular dependencies are reported with `CircularDependencyError` instead of providing
  partially initialized objects. Break them by separating responsibilities.
- Injection also works with `from __future__ import annotations`, as long as the injected class
  is importable at runtime (not only under `TYPE_CHECKING`).

### Interfaces and implementations

There is no automatic resolution by superclass. For an interface with a concrete
implementation, write the long form of `Inject` and name the implementation with `Autowire`:

```python
from pathlib import Path
from typing import TYPE_CHECKING, Annotated

from patera import Request, Response, Service
from patera.controller import Controller, get, path
from patera.injectable import Autowire

if TYPE_CHECKING:
    from app import App


class NoteStorage(Service["App"]):
    async def read(self, name: str) -> str:
        raise NotImplementedError


class FileNoteStorage(NoteStorage):
    async def read(self, name: str) -> str:
        return Path("notes", f"{name}.txt").read_text(encoding="utf-8")


@path("/api/notes")
class NotesApi(Controller["App"]):
    storage: Annotated[NoteStorage, Autowire(FileNoteStorage)]

    @get("/<name>")
    async def note(self, req: Request, name: str) -> Response:
        return req.res.text(await self.storage.read(name))
```

- `Inject[X]` is shorthand for `Annotated[X, Autowire()]`; `Autowire(target)` picks the class to
  create instead of `X`.
- The attribute is typed as the interface, so type checkers and editors only offer
  `NoteStorage` methods.
- The implementation is registered under its own name (`FILE_NOTE_STORAGE`): injecting
  `FileNoteStorage` directly elsewhere returns the same instance.
- `Inject[NoteStorage]` without a target creates a plain `NoteStorage`; it never finds a
  registered subclass.

## Request-scoped services

By default a service is application-scoped: one instance, shared by every request. Mark a
service with `@request_scoped` to get one instance per request instead:

```python
from patera import Service, request_scoped
from patera.injectable import Inject


@request_scoped
class RequestAudit(Service["App"]):
    log: Inject[AuditLog]  # an application-scoped service

    def init(self) -> None:
        self.notes: list[str] = []

    def note(self, message: str) -> None:
        self.notes.append(message)

    async def dispose(self) -> None:
        self.log.write(self.notes)
```

Inject it like any other service (`audit: Inject[RequestAudit]`), in controllers, middleware,
application-scoped services or other request-scoped services:

- It is created the first time a request uses it. Every component that injects it gets that
  same instance for the rest of the request; the next request gets a new one.
- When the request ends, after the response has been sent, Patera calls each instance's
  `dispose()` in reverse creation order, then closes the scope. Override `dispose()` (sync or
  async) to release what the instance holds; the default does nothing. A WebSocket connection
  is one scope, from accept to close.
- An application-scoped service can inject a request-scoped one: the attribute returns the
  current request's instance on every access. Do not keep that instance in another attribute,
  or it outlives its request.
- Using a request-scoped service where no request is active raises `RequestScopeError`: in
  `init()` of an application-scoped component, at startup, in a CLI command, or in a background
  task that runs after its request has ended. Pass data to background work, not request-scoped
  services.
- Work outside a request opens a scope of its own:

  ```python
  from patera import request_scope

  async with request_scope(app):
      await reports.build()   # request-scoped services live until the block ends
  ```

- Only services can be request-scoped; `@request_scoped` on an extension raises `TypeError`.
  A request-scoped service is never in the application's registry, so it cannot be listed in
  `app_extensions` or fetched with `get_extension`, and its `init()` cannot add startup or
  shutdown methods. `@app_scoped`, also for services only, marks the default explicitly or
  resets a subclass of a request-scoped service.
- With `DEBUG` on, the startup log lists the request-scoped services and the components that
  inject them.

The [service scopes example](https://github.com/MarkoSterk/patera/tree/main/examples/service_scopes)
shows both scopes in one application.

## Service configuration

`self.configs` of a service returns the configuration field named after the class in
UPPER_SNAKE_CASE (`GreetingService` → `GREETING_SERVICE`). The second type argument of
`Service[...]` / `BaseExtension[...]` declares the configuration model, which means:

- the field must be declared on the config class, even when every setting has a default. The
  application checks every service, extension and middleware with a settings model at startup,
  including request-scoped services, and refuses to start when a field is missing, `None`, or
  invalid for the model (`ComponentConfigurationError`, naming the field to add),
- a configuration model instance in the config class is used as is,
- a plain dict is validated with the model,
- environment variables (for example `PATERA_GREETING_SERVICE__PREFIX=Hi`) fill the declared
  field; they cannot stand in for a missing declaration,
- a settings model without any fields needs no declaration.

```python
class Config(BaseConfig):
    BASE_PATH: str = os.path.dirname(__file__)
    GREETING_SERVICE: GreetingSettings
```

```sh
# .env
PATERA_GREETING_SERVICE__PREFIX=Welcome
```

## Creating services at startup

Services and extensions that must exist from startup (for example an extension that registers
middleware) are listed in `App.app_extensions`; others are created when they are first injected. List order alone does
not establish all dependency ordering, since injection can construct a service earlier.

### Extensions for one environment

The `APP_EXTENSIONS` setting names extensions to create in addition to `app_extensions`, as
`package.module:ClassName` import strings. Because it is a setting, each environment can list
different extensions, usually in its `.env` file:

```text
# .env on the production server
PATERA_APP_EXTENSIONS=patera.telemetry:Telemetry,app.extensions.audit:AuditLog
```

A JSON list works as well (`PATERA_APP_EXTENSIONS='["patera.telemetry:Telemetry"]'`), and a
config class can set the field like any other.

- Extensions from `APP_EXTENSIONS` are created after those in `app_extensions`, in the order
  listed. An extension listed in both places is created once.
- A module named only here is imported only where it is listed, so its package does not have to
  be installed anywhere else. That is the main reason to use the setting: production can run
  telemetry without development installing the OpenTelemetry packages.
- Put extensions here that nothing injects. A component that injects an extension creates it in
  every environment, listed or not; Patera then logs a warning naming the components.
- An entry that cannot be imported, or that is not a service or extension class, stops the
  application with an error naming the entry.
- To keep an extension installed but switch it off, use its own setting where it has one, such as
  telemetry's `ENABLED`.
- With `DEBUG` on, the application logs its extensions at startup, one line per instance: the
  Patera class it builds on (`Repository`, `SqlDatabase`, `service` for a plain `Service`,
  `extension` for a plain `BaseExtension`, and so on) and where it came from: `app_extensions`, `APP_EXTENSIONS`, or `created on demand`,
  by injection or by another extension (a database manager creates its databases).

Its settings are declared on the config class like any other component's, so the settings model
must be importable wherever the config class is. Settings may exist for an extension that a given
environment does not list; an extension can never exist without its settings. The values can
then come from that environment:

```text
PATERA_TELEMETRY__SETUP_SDK=true
PATERA_TELEMETRY__INSTRUMENT=["sqlalchemy", "httpx"]
```

Retrieve any service with `app.get_extension(GreetingService)`.

To write reusable services with their own controllers, middleware and lifecycle hooks, see
[Custom extensions](custom-extensions.md).
