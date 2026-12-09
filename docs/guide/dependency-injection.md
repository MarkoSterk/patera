# Services and dependency injection

Application services are subclasses of `Service`. Each service is a **singleton per
application**. Declare dependencies with `Inject[...]` on the application class, controllers,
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
- There is one instance per application, with **no request or transient scope**. Do not store
  the current user, request or database session on a service.
- Registry keys derive from class names; distinct classes with the same name collide.
- Injectable classes must accept the application as their only constructor argument. Wrap
  libraries that need other constructor arguments in a service.
- Circular dependencies are reported with `CircularDependencyError` instead of providing
  partially initialized objects. Break them by separating responsibilities.
- Injection also works with `from __future__ import annotations`, as long as the injected class
  is importable at runtime (not only under `TYPE_CHECKING`).

### Interfaces and implementations

There is no automatic resolution by superclass. For an interface with a concrete
implementation, use `Autowire`:

```python
from typing import TYPE_CHECKING, Annotated

from patera.injectable import Autowire, Inject

if TYPE_CHECKING:
    from app import App


class NotesApi(Controller["App"]):
    storage: Annotated[Storage, Autowire(FileStorage)]
```

## Service configuration

`self.configs` of a service returns the configuration field named after the class in
UPPER_SNAKE_CASE (`GreetingService` → `GREETING_SERVICE`). The second type argument of
`Service[...]` / `BaseExtension[...]` declares the configuration model, which means:

- a configuration model instance in the config class is used as is,
- a plain dict (for example from `PATERA_GREETING_SERVICE__PREFIX=Hi`) is validated with the model,
- a missing configuration falls back to the model's defaults, or raises a clear error if the
  model has required fields.

```python
class Config(BaseConfig):
    BASE_PATH: str = os.path.dirname(__file__)
    GREETING_SERVICE: GreetingSettings = GreetingSettings(PREFIX="Welcome")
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

The settings of such an extension usually come from the same environment, and the config class
does not need a field for it. When it has none, the extension's settings are read from
`PATERA_<NAME>__<FIELD>` variables or from a JSON object in `PATERA_<NAME>`:

```text
PATERA_TELEMETRY__SETUP_SDK=true
PATERA_TELEMETRY__INSTRUMENT=["sqlalchemy", "httpx"]
```

Retrieve any service with `app.get_extension(GreetingService)`.

To write reusable services with their own controllers, middleware and lifecycle hooks, see
[Custom extensions](custom-extensions.md).
