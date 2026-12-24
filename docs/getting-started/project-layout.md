# Project layout and auto-discovery

When the application is created, Patera imports every module in well-known folders inside the
application package and registers the classes it finds. The file name does not matter: what
counts is the **folder** and the **decorator** on the class.

| Kind | Folders | Registered when |
| --- | --- | --- |
| Controllers | `api`, `public`, `controllers`, `routers`, `routes` | decorated with `@path` |
| Exception handlers | `exceptions`, `exc_controllers` | decorated with `@exception_handler` |
| Middleware | `middleware`, `middlewares` | decorated with `@middleware` |
| CLI controllers | `cli`, `cli_controllers`, `clis` | decorated with `@cli_controller` (CLI mode only) |
| Loggers | `logging`, `loggers` | decorated with `@logger` |

Folders are searched recursively. Include `__init__.py` files so the folders are packages.
Modules whose file or folder name starts with `_` (such as `__init__.py`, `_helpers.py` or an
`_internal/` folder) are not imported, so keep code that must not run at startup there or outside
the discovery folders.

A typical project:

```text
app/
  __init__.py                              # @app class App(Patera[Config])
  configs.py
  api/
    __init__.py
    greeting_api.py                        # controllers
  controllers/
    page_controller.py
  middleware/
    request_id_middleware.py               # middleware
  exceptions/
    app_exception_handler.py               # exception handlers
  cli/
    tools_cli.py                           # CLI controllers
  logging/
    audit_logger.py                        # additional log sinks
  services/                                # not discovered: import what you use
  templates/
  static/
```

!!! note "Models and services are not discovered"

    Only the component kinds above are discovered. Services, database models and other modules
    are used through imports and [dependency injection](../guide/dependency-injection.md).

## Packaged applications

Patera looks for `.py` files. For a discovery folder without any, it asks Python's import system for
the modules instead, so discovery also works in an Android app, whose modules stay inside the APK,
and in a package that contains only compiled `.pyc` files.

There, a folder *inside* a discovery folder (`api/v1/`) is found only when it has an `__init__.py`;
without one its modules are silently left out. The discovery folder itself (`api/`) does not need
one.

## Controlling discovery

- Add folders with the `CONTROLLER_FOLDERS`, `CLI_CONTROLLER_FOLDERS`,
  `EXCEPTION_HANDLER_FOLDERS`, `MIDDLEWARE_FOLDERS` and `LOGGER_FOLDERS` options.
- Modules whose name starts with `_` are not imported.
- Classes marked with `@ignore` are skipped.
- Classes (and endpoint methods) marked with `@development` are only registered when `DEBUG` is on.
- Anything can also be registered explicitly with the `register_*` methods of the
  [application](../guide/application.md): `register_controller(...)`,
  `register_exception_handler(...)`, `register_middleware(...)`.

```python
from typing import TYPE_CHECKING

from patera import development, ignore
from patera.controller import Controller, get, path

if TYPE_CHECKING:
    from app import App


@path("/debug")
@development              # only exists with DEBUG=True
class DebugApi(Controller["App"]):
    ...


@ignore                   # never registered
@path("/legacy")
class LegacyApi(Controller["App"]):
    ...
```

## Seeing what was discovered

With `DEBUG` on (as with `patera dev`), the application logs a discovery report at startup: the
folders searched for each kind, what each imported module registered, and why classes were
skipped. A configured folder that does not exist is reported too, so a typo in
`CONTROLLER_FOLDERS` does not go unnoticed.

```text
Auto-discovery (shown because DEBUG is on):
  Loggers: no modules found (no discovery folder exists)
  CLI controllers (registered only by CLI commands): no modules found (no discovery folder exists)
  Controllers (api, controllers):
    api/greeting_api.py: GreetingApi
    controllers/base.py: nothing registered; skipped BaseApi (no @path)
    controllers/users.py: UsersApi; skipped LegacyApi (@ignore)
    CONTROLLER_FOLDERS: folder 'contollers' does not exist
  Exception handlers (exceptions):
    exceptions/app_exception_handler.py: AppExceptionHandler
  Middleware (middleware):
    middleware/request_id_middleware.py: RequestIdMiddleware
```

A "no `@path`" entry is expected for a base class that other controllers extend; for any other
class it usually means a missing decorator.

### The "No controllers are registered" warning

An application that has no controllers when startup ends logs one warning, with or without
`DEBUG`. It names the folders searched and the classes skipped. Controllers found by discovery,
registered with `register_controller(...)` or registered by an extension all count, and so do static
pages (`USE_STATIC_PAGES`). CLI commands do not log it.

## Application package name

The application package is called `app` by default. If yours has another name, set the
`APP_PACKAGE` option and the `PATERA_APP_PACKAGE` environment variable for the `patera`
command (see [Running the application](running.md)).
