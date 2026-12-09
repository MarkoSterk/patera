# Services and dependency injection

```python
from typing import TYPE_CHECKING

from patera import HttpStatus, MediaType, Service, Request, Response
from patera.injectable import Inject
from patera.controller import Controller, path, get, produces

if TYPE_CHECKING:
    from app import App


class GreetingService(Service["App"]):
    def greet(self, name: str) -> str:
        return f"Hello, {name}!"

@path("/hello")
class HelloController(Controller["App"]):
    greetings: Inject[GreetingService]

    @get("/<name>")
    @produces(MediaType.APPLICATION_JSON, HttpStatus.OK)
    async def hello(self, req: Request, name: str) -> Response:
        return req.res.json({"message": self.greetings.greet(name)})
```

`Service` and `BaseExtension` are separate classes. Use `Service` for application
logic: its `init()` may add startup/shutdown methods but cannot register
controllers, routes, middleware, CLI controllers, exception handlers, templates,
URL aliases or request observers (that raises `RuntimeError`). Use `BaseExtension`
when the class extends the application itself. Repositories are services.
Dependencies are class annotations, resolved before `init()` on services and
extensions and `@after_init` hooks on controllers.
Use concrete, runtime-importable types. Avoid hiding injected types behind
`TYPE_CHECKING`; unresolved string annotations can prevent discovery of injection
metadata. Check existing annotations before introducing postponed evaluation.

By default there is one instance per application; do not store current users,
requests, or sessions on those instances. For per-request state mark a service
`@request_scoped` (from `patera`): one instance per request, created on first
use, shared by every injector during that request, and `dispose()` (optional,
sync or async) runs after the response. Application-scoped components may inject
it; the attribute resolves per request. Use outside a request raises
`RequestScopeError`; CLI commands, jobs and tests open a scope with
`async with request_scope(app):`. Only `Service` subclasses can be request-scoped,
they never enter the registry (`app_extensions`, `get_extension`), and their
`init()` cannot add startup/shutdown methods. `@app_scoped` marks the default
explicitly, e.g. on a subclass of a request-scoped service; both decorators raise
`TypeError` on anything but a `Service` (extensions are always app-wide). Example:
`examples/service_scopes`. Registry keys derive from class names; distinct
classes with the same name collide.

There is no automatic resolution by superclass: `Inject[Interface]` creates the
interface class itself and never finds a registered subclass. To depend on an
interface and choose its implementation, write the long form of `Inject`
(`Inject[X]` is `Annotated[X, Autowire()]`) and name the target:

```python
from pathlib import Path
from typing import TYPE_CHECKING, Annotated

from patera import Service
from patera.injectable import Autowire

if TYPE_CHECKING:
    from app import App


class NoteStorage(Service["App"]):
    async def read(self, name: str) -> str:
        raise NotImplementedError


class FileNoteStorage(NoteStorage):
    async def read(self, name: str) -> str:
        return Path("notes", f"{name}.txt").read_text(encoding="utf-8")


class NotesService(Service["App"]):
    storage: Annotated[NoteStorage, Autowire(FileNoteStorage)]

    async def note(self, name: str) -> str:
        return await self.storage.read(name)
```

Type checkers see `NoteStorage`; Patera creates `FileNoteStorage`, registered
under `FILE_NOTE_STORAGE`, so injecting `FileNoteStorage` directly elsewhere
returns the same instance. Put each class in its own file in an application.

Injectable classes must accept the application as their constructor argument.
Wrap libraries requiring additional constructor arguments in a service. Break
circular dependencies by separating responsibilities; the resolver reports
`CircularDependencyError` rather than providing partially initialized objects.

Sources: tutorial chapter 2; architecture chapter 6.
