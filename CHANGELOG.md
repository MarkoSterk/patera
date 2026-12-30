# Changelog

All notable changes to Patera and its extension packages. Until version 1.0, a minor release may
contain breaking changes; they are listed first in each release.

## patera 0.131.0 and extensions 0.21.0 (2026-12-30)

### Added

- **patera-database:** `POOL_SIZE`, `POOL_MAX_OVERFLOW`, `POOL_TIMEOUT` and `POOL_RECYCLE` in
  `SqlDatabaseConfig` set the connection pool of each server worker. The defaults are the values used
  before: 5 connections kept open, 10 more under load, 30 seconds of waiting, replaced after 30
  minutes. Upgrade: a setting with one of these names had no effect before; check its value.

### Changed

- **patera-database:** `@query` methods read their signature, annotations and SQL once instead of on
  every call.
- **patera-database:** requires SQLAlchemy 2.1 (before: 2.0). Upgrade: after a `join`, `filter_by`
  looks for the column in every joined model instead of the last one, and raises
  `AmbiguousColumnError` when several have it; name the model instead, as in
  `.filter(Author.name == "Ann")`. A `DATABASE_URI` should name its driver, as in
  `postgresql+asyncpg://`; without one, SQLAlchemy now picks psycopg 3 for PostgreSQL. See
  [SQLAlchemy's migration guide](https://docs.sqlalchemy.org/en/21/changelog/migration_21.html) for
  the rest.
- **patera-telemetry:** the `sqlalchemy` extra (and `all`) works with SQLAlchemy 2.1. The
  `sqlalchemy`, `httpx` and `redis` extras require version 0.67b0 or newer of their OpenTelemetry
  instrumentation.
- **Core:** each HTTP request is logged once, when its response is sent, instead of once on arrival and
  once with the response. The record starts with `HTTP request.` and has the client, scheme, method,
  path, query string and status code. Requests no route matched have it too, in place of
  `Path ... does not exist`. A WebSocket connection is still logged when it opens. Upgrade: change log
  filters that look for `HTTP response.`.
- **Core:** the `ENQUEUE` queue of `DEFAULT_LOGGER`, `LOG_FILES` and custom loggers stays inside the
  process instead of passing each record through a `multiprocessing` pipe, which makes logging a
  request several times cheaper. Each server worker writes its own records, as before. A process
  forked after the application was created (`gunicorn --preload`) now writes its records itself
  instead of sending them to the parent. `ENQUEUE` also works on Android and iOS; it is still off
  there by default.
- **Core:** with `ENQUEUE`, the background thread also formats the records and writes those that wait
  for a file or the console in batches, which makes logging a request a third to almost a half
  cheaper. Records with an exception, with `extra` values that can change or with `opt(raw=True)` or
  `opt(colors=True)` are formatted at once, as before. Sinks and rotation functions of the application
  still get one record at a time, and files rotate between the same records.
- **Core:** the documented Uvicorn command has `--no-access-log`. Without it, Uvicorn and Patera both
  log every request, which can halve the number of requests handled per second. Upgrade: add the
  option if you start Uvicorn yourself. `patera dev` and `patera prod` log requests once, as before.
- **Core:** a finished request, its response and the response body are freed at once instead of by the
  garbage collector, which makes endpoints that return many models faster. Upgrade: code that keeps
  only a response after its request has ended can no longer read `response.request`; keep the request.
- **Core:** the response body is released as soon as it is encoded, before it is sent. Under load, this
  saves endpoints that return many models most of the garbage collector's work. Upgrade: `res.body` is
  `None` in `req.on_finish` callbacks and once an overridden `send_response` has sent the response;
  middleware sees the body as before.
- **Core:** routes without parameters are found in a table instead of by Werkzeug's matcher, files up
  to 1 MB are sent with one visit to a worker thread instead of four, and the CORS settings of an
  endpoint are worked out once. Upgrade: changing the `CORS_*` settings or an endpoint's `@cors`
  options while the application runs no longer has an effect on endpoints already requested.
- **Core:** requests are handled faster: a handler's signature is read once instead of on every
  request, checking whether a function is asynchronous costs less, and the list fields of a
  `QueryParams` or form model are worked out once.
- **patera-apiinterface, patera-aiinterface:** the signature and return type of an interface method
  are read on its first call instead of on every call.

### Fixed

- **Core:** variables for single fields of an optional settings model, or of models in a dictionary, are
  no longer ignored without an error, as in `PATERA_ASSISTANT__AUGMENTATION__MATCH_LIMIT=4`. Before,
  only one JSON value for the whole model worked. Upgrade: such variables now take effect; check their
  values.
- **patera-desktop, patera-mobile:** packaging accepts `SECRET_KEY: str` without a value, since the
  program makes its own key at its first start. Before, it asked for the key in `desktop.env` or
  `mobile.env`, which everyone with a copy can read. New files no longer list `SECRET_KEY`.
- **Core:** `PATERA_ACCESS_LOG=true` turns on Uvicorn's request log in `patera dev`. Before, it had no
  visible effect.
- **patera-database:** a request no longer fails when PostgreSQL closed its pooled connection just
  before, as in a restart. SQLAlchemy 2.0.48 and 2.0.49 raised an error with asyncpg instead of
  replacing the connection.
- **Core:** several server workers can share a log file that rotates. Before, two workers could rotate
  it at the same moment and lose records, and a worker kept writing to a file another one had renamed.
  This applies to `LOG_FILES` and to file sinks of loggers with `ROTATION`. A lock file,
  `.patera.jsonl.lock`, appears next to the log file. `ROTATION=None` is no longer needed with several
  workers.

## patera 0.130.1 and extensions 0.20.1 (2026-12-26)

### Fixed

- **patera-admin:** with SQLAlchemy 2.1, which new installations get, forms save the value of a JSON
  column again. In 0.19.0 and 0.20.0 they stored its text as a JSON string, `"{\"a\": 1}"` instead of
  `{"a": 1}`, without an error. The update form showed an object as `[object Object]`, and saving it,
  even to change another field, replaced the object with that text. SQLAlchemy 2.0 was not affected in
  0.20.0, except for JSON columns inside a `TypeDecorator`. Upgrade: check the JSON columns of records
  saved in Admin with SQLAlchemy 2.1. Wrong values are not repaired; the form shows them as text in
  quotes, and saving the JSON without the quotes corrects them.
- **patera-admin:** with SQLAlchemy 2.1, forms with a value for a PostgreSQL `BIT` column no longer
  fail with status 500.

## patera 0.130.0 and extensions 0.20.0 (2026-12-26)

### Added

- **patera-admin:** `SelectInput` can read its choices from an endpoint of the application with
  `options_url`, instead of `options` in the model's metadata. The browser loads them each time the
  form opens. The endpoint answers with a JSON object of values and labels or a list of pairs.
- **patera-admin:** the new custom form field `JsonInput` edits JSON and reports mistakes while typing,
  for JSON and array columns and for text columns that hold JSON.

### Changed

- **patera-admin:** Admin rejects changes that pages of other sites send through a signed-in
  administrator's browser (CSRF). `POST`, `PUT`, `PATCH` and `DELETE` requests to Admin's own routes
  answer `403` unless the `Sec-Fetch-Site` or `Origin` header shows the application's own origin.
  Requests with neither header, such as those of scripts and test clients, work as before. Upgrade:
  an application whose pages on another origin, including another subdomain, send changes to Admin
  must list that origin in the new `TRUSTED_ORIGINS` setting of `AdminConfig`. Behind a reverse
  proxy on plain HTTP, the proxy must pass on the original `Host` header. The Admin dashboard guide
  explains both under "Requests from other sites".
- **patera-admin:** the application does not start when the `Meta` of an exposed model names a
  database column whose attribute has another name, because a field meant to be hidden would be
  shown. The error names the setting, the model and the attribute to use. A model imported after the
  startup is checked when it is opened in Admin. Other unknown names in `Meta`, such as typing
  mistakes, log a warning.
- **patera-caching:** while Redis cannot be reached, cached routes answer without the cache instead
  of failing with status 500. `get()` finds nothing, `set()` stores nothing, one warning is logged and
  Redis is tried again after 5 seconds. `delete()` and `clear()` still raise the error, and so does a
  wrong password. Connecting and each command time out after 2 seconds (no limit, or redis-py's own,
  before); `socket_timeout` and `socket_connect_timeout` in `REDIS_URL` change this. The Redis backend
  now needs redis-py 5.0.1 or later.

### Fixed

- **Core:** `PateraTestClient` raises the exception of a startup or shutdown method that fails. Before,
  it waited 5 seconds and raised an empty `TimeoutError`; the real error was only in the log. A test
  that expects the `TimeoutError` must expect the real exception instead.
- **Core:** an application that fails to start closes its log outputs, both when its construction fails
  and when a startup method raises. They stayed open before, and a test suite that builds such
  applications could hang. Log messages written after the failure no longer reach these outputs.
- **Core:** `patera cli --env-file` with a file that does not exist ends with a one-line error and exit
  status 1, like `patera dev`, `patera prod` and `patera test`, instead of a traceback.
- **patera-migrate:** the migration commands work with PostgreSQL. They passed Pyway the database type
  `postgresql`, which it does not know, and failed. `mariadb` URLs are passed on as `mysql`. Setting
  `database_type: postgres` in `.pyway.conf` is no longer needed, and still works. User names,
  passwords and database names with a space, a quote or a backslash work with PostgreSQL too.
- **patera-migrate:** `migrate:checksum` finds migrations whose version is written without leading
  zeros, such as `V1_0__create_notes.sql`.
- **patera-caching and patera-migrate:** `REDIS_URL`, `REDIS_PASSWORD`, `KEY_PREFIX`, `SQLITE_*` and
  `MIGRATE_*` can be set with single environment variables, such as
  `PATERA_PUBLIC_CACHE__REDIS_URL` or `PATERA_MAIN_DB__MIGRATE_TABLE`. They were ignored before, and
  worked only in Python or as JSON. Check your environment for such variables: they now take effect.
- **patera-caching:** with redis-py 8, more than 100 cache requests at the same time failed with
  `MaxConnectionsError`. They now wait for a free connection of the pool (100 by default,
  `max_connections` in `REDIS_URL`).
- **patera-caching:** characters such as `*` and `[` in `KEY_PREFIX` are read literally in Redis.
  Before, `clear()` and pattern deletes could miss the cache's own entries or remove those of another
  prefix. Wildcards with `?` and `[!1]` now match in Redis as they do in the other backends.
- **patera-admin and patera-database:** the Admin overview page of a PostgreSQL database opens; it
  failed with status 500 because it expected values that only SQLite has. The overview no longer
  counts PostgreSQL's own `information_schema`, and tables without statistics count as 0 rows
  instead of -1.
- **patera-admin:** forms save JSON columns, PostgreSQL arrays, and `dict` and `list` fields of
  `add_to_form`, which are edited as JSON text. Before, every value was refused with status 422, and
  the update form showed `[object Object]`. An emptied nullable JSON column becomes `NULL`.
- **patera-admin:** a value that the database refuses is reported in the form instead of failing with
  status 500: `409` for duplicate values and references between records, `422` for missing values,
  values that do not fit their column and broken check constraints. The forms now also name the
  fields that were refused; before, they only said "Invalid record data."
- **patera-admin and patera-database:** models whose attributes have other names than their columns
  (`title = mapped_column("title_text")`) work in Admin. Before, their forms failed with status 500.
  `Meta` names the attributes. `primary_key_names()` returns attribute names too.
- **patera-admin:** record lists are ordered by the primary key after `order_table_by`, so records no
  longer move between pages in PostgreSQL when one is changed.

## patera 0.129.0 and extensions 0.19.0 (2026-12-24)

Every extension package now has the same version, 0.19.0, including patera-desktop-ui (0.8.3 before),
patera-joltui (0.7.3), patera-telemetry (0.3.3) and the new patera-mobile. They stay in step from now
on.

### Added

- **patera-mobile 0.19.0 (new package, experimental):** Android and iOS apps from a Patera
  application (`patera[mobile]`). The application runs on the phone itself and a web view shows its
  pages, so the app needs no server and works offline; Briefcase builds it, with Python 3.13. The
  `Mobile` extension adds the CLI commands `mobile:config`, `mobile:env`, `mobile:check`,
  `mobile:run` and `mobile:package`. Only the app's own web view can reach the application, and
  settings come from `mobile.env` instead of `.env`. The packaged files are not signed. Tested on
  Android 15 and 17 emulators, an iOS 27.3 simulator and an iPhone 12 with iOS 27.2.1 so far, not on
  real Android phones or through the stores. See the
  [Mobile applications](docs/extensions/mobile.md) page.
- **Core:** an application that has no controllers when startup ends logs a warning with the folders
  searched and the classes skipped, instead of silently answering 404. Controllers registered by
  hand or by an extension and static pages count; CLI commands do not log it.

### Changed

- **Core and patera-desktop:** the code that a mobile extension needs as well moved from
  patera-desktop to a new core module, `patera.embedded`: the user's data folder, the installation's
  port, the program's settings file, running uvicorn on a background thread, and choosing which files
  go into a program. Everything can still be imported from `patera.desktop`, and existing spec files
  keep working. Uvicorn stays a dependency of the extensions, not of the core.
- **patera-auth:** no longer depends on `cryptography`, which has no builds for Android and iOS with
  Python 3.13. Signed cookie values are now signed with Python's own `hmac` module; the format and
  the signatures are identical, so cookies signed by earlier versions stay valid, and the other way
  round. A signature is only accepted exactly as it was written: other base64 spellings of the same
  bytes (missing or added padding, characters that decoders ignore) are rejected on every Python
  version. Upgrade: an application that uses `cryptography` itself, for example for RS256 or ES256
  tokens through PyJWT, must now list it as its own dependency (`cryptography` or `pyjwt[crypto]`).

### Fixed

- **patera-desktop:** a packaged program on macOS, and on Linux with Python 3.14, started copies of
  itself without end while the log queue was on (`ENQUEUE`, the default). `run_in_window` now calls
  `multiprocessing.freeze_support()` first. Build the program again to get the fix; the spec file does
  not change.
- **All extensions:** every extension package now requires the same core, `patera>=0.129`, so the
  core and the extensions are upgraded together. patera-desktop and patera-mobile need the new
  `patera.embedded`. Since 0.18.0, patera-database, patera-email, patera-migrate and
  patera-aiinterface also need `patera.service`, which cores before 0.128 do not have, but still
  declared `patera>=0.121`: upgrading only the extensions could install a combination that failed on
  import with `ModuleNotFoundError: No module named 'patera.service'`.
- **Core:** an application with the default logging settings starts on Android and iOS.
  `DEFAULT_LOGGER.ENQUEUE` and `LOG_FILES.ENQUEUE` now default to `False` there, since the queue
  needs `multiprocessing` locks, which phones lack; the default stays `True` everywhere else. When
  `ENQUEUE` is turned on for a sink on a system without these locks, startup fails with an error
  that names the setting instead of `No module named '_multiprocessing'`.
- **Core:** auto-discovery finds modules that have no `.py` file on disk. In an Android app, whose
  modules stay inside the APK, controllers, middleware, exception handlers, CLI controllers and
  loggers were silently skipped and every route answered 404. A discovery folder without `.py` files
  is now searched through Python's import system; one with `.py` files is searched as before. This
  also loads discovery folders that contain only compiled files, which were ignored. Folders inside a
  discovery folder need an `__init__.py` to be found this way.

## patera 0.128.1 and extensions 0.18.1 (2026-12-17)

Patch release of core and every extension package (patera-desktop-ui 0.8.1, patera-joltui 0.7.1,
patera-telemetry 0.3.1).

### Added

- **patera-desktop:** `ALLOW_DOWNLOADS` setting (default `False`). On, the window lets the page
  download files (links with a `download` attribute, responses sent as attachments) and asks the
  user where to save each one; until now downloads were always ignored. Set it in code or with
  `PATERA_DESKTOP__ALLOW_DOWNLOADS=true` in `desktop.env`.

## patera 0.128.0 and extensions 0.18.0 (2026-12-09)

### Breaking changes

- **Core:** `Service` is no longer an alias of `BaseExtension`; the two are separate classes on a
  shared base (`patera.component.Component`). Both are injected, registered once per application,
  configured by class name and can be listed in `app_extensions` / `APP_EXTENSIONS`. A service is
  constructed without the registration snapshot and rollback, and its `init()` cannot register
  controllers, routes, middleware, CLI controllers, exception handlers, templates, URL aliases or
  request observers: that raises `RuntimeError`. Startup and shutdown methods are still allowed.
  An extension created while a service is constructed (an injected dependency) may register as
  before. Upgrade: a `Service` subclass whose `init()` registers any of those must subclass
  `BaseExtension` instead. `isinstance(obj, BaseExtension)` is now false for services.
- **patera-database:** `Repository` subclasses `Service` instead of `BaseExtension`.
- **patera-email:** `EmailClient` subclasses `Service` instead of `BaseExtension`. A subclass whose
  `init()` registers template paths or other parts of the application now raises
  `RuntimeError`; keep e-mail templates in the application's template folders.
- **Core:** the extensions report shown with `DEBUG` labels a plain `Service` as `service` and a
  plain `BaseExtension` as `extension` (it said `service` for both).
- **Core:** component settings must be declared on the application's config class. Every service,
  extension and middleware with a settings model (the second type argument) needs its field,
  named after the class in UPPER_SNAKE_CASE, even when all its settings have defaults. The
  application checks them all at the end of construction and again when the HTTP app is built,
  including request-scoped services and dependencies reached only through injection, and raises
  one `ComponentConfigurationError` (a `TypeError`) listing every missing, `None` or invalid field.
  Removed: the fallback to the model's defaults when no field exists, the lookup by the plain
  class name, and reading `PATERA_<NAME>__<FIELD>` variables for undeclared fields (an extension
  listed only in `APP_EXTENSIONS` now needs its field too; environment variables still fill
  declared fields). A settings model without any fields needs no declaration. Upgrade: add a
  field for each component the error lists, for example
  `JWT_AUTHENTICATION: AuthConfig = AuthConfig()`.

### New

- **Core:** request-scoped services. `@request_scoped` on a `Service` gives it one instance per
  request (or WebSocket connection), created on first use and shared by every component that
  injects it during that request. Its optional `dispose()` (sync or async) runs after the
  response, in reverse creation order. Application-scoped components may inject request-scoped
  services; the attribute resolves to the current request's instance. Use outside a request, or
  after it has ended, raises the new `RequestScopeError`. `request_scope(app)` opens a scope for
  CLI commands, jobs and tests. `@app_scoped` marks the default explicitly on a service, or resets a subclass of a
  request-scoped one; both decorators accept only `Service` subclasses. The `DEBUG` startup
  report lists request-scoped services. New example: `examples/service_scopes`.
- **Core:** configuration errors that stop the application (missing or invalid component settings,
  an invalid config class, a missing `@app` decorator) are printed as a framed block on standard
  error, after the queued log lines, instead of one line among the log output. Errors of the
  config class list each field and problem without the input values, and name the environment
  variable to set for a missing field. Under `patera dev` the report says that the server waits
  for a change, and the worker exits without a traceback; the reloader restarts on the next save.

### Fixed

- Log file retention keeps the newest rotated files on Linux. Loguru's count
  retention broke modification-time ties by keeping the oldest name, so files
  rotated within one clock tick could delete the newest rotation instead.

## patera 0.127.x and extensions 0.16.0 (2026-11-13)

### Breaking changes

- **patera-admin:** `AdminInterface.managed_models` was removed. A model is managed in Admin when
  its `Meta` sets `expose_in_admin = True` (a new `ModelMeta` field in patera-database). Admin
  shows a database marked with the new `@admin_database` decorator, or one with an exposed model,
  and finds the models through the database, so a database can be shown with no models: its
  overview page works on its own. Upgrade: delete `managed_models` and set `expose_in_admin = True`
  in the `Meta` of each model it listed (or once in a shared base model's `Meta`). Databases that
  were shown only because another database had managed models now need `@admin_database`.

- **Core:** auto-discovery no longer filters by file name. Every module in a discovery folder
  (`api`, `controllers`, `exceptions`, `middleware`, `cli`, `logging` and the others, plus the
  `*_FOLDERS` options) is imported, so `controllers/users.py` is found without `controller` in
  its name. Modules whose file or folder name starts with `_` are not imported. A module in a
  discovery folder that was skipped before because of its name now runs at startup; rename it with
  a leading `_` or move it out of the folder if it must not. Modules are imported in path order,
  and a class imported into several discovered modules is handled once.
- **Core:** middleware orders are no longer renumbered. Two middleware with the same order up to 0
  (the framework's range, where the official extensions sit) raise `ValueError` when the second
  one registers, instead of moving it to the next free number; an extension that adds middleware
  must claim an order of its own. Application middleware with the same positive order now share
  it and run in registration order, without a warning.

### Added

- **patera-migrate:** `db.migrations.status()` compares a database's migration scripts with its
  migration history without running Pyway: it reads the folder and queries the history table
  through the application's own connection, so it is safe while the application serves requests.
  It returns a `MigrationsStatus` (`current_version`, `pending`, `problems`) of `MigrationInfo`
  entries whose `MigrationState` is `applied`, `pending`, `checksum_mismatch`, `name_mismatch`,
  `missing_file` or `invalid_name`. `script_names()` lists the scripts, `script(name)` reads one
  (listed scripts only), and `migrations_path` is the folder.
- **patera-database:** `SqlDatabase.migrations` is the database's migration helper, or None
  without `Migrate`; `SqlDatabase.has_table(name)` checks for a table.
- **patera-admin:** the database overview page lists the database's migrations with their state,
  the current version and the pending scripts, and opens each script read-only. It does not run
  migrations.

- **Core:** with `DEBUG` on, the application logs an auto-discovery report at startup: the
  folders searched for each component kind, what each imported module registered, classes skipped
  (`@ignore`, `@development`, or a missing decorator such as `@path`), and configured discovery
  folders that do not exist.
- **Core:** relative middleware placement. `@middleware(before=X)` and `@middleware(after=X)`, and
  the same arguments on `register_middleware`, put a middleware directly before or after the
  middleware class `X` (or its only registered subclass, so `before=Authentication` works with the
  application's own authentication class), also between the framework's layers. Give one of
  `order`, `before` and `after`. Placement is resolved when the chain is built; a class that is not
  registered, an ambiguous base class or a cycle raises `ValueError` at startup.
- **Core:** with `DEBUG` on, the resolved middleware chain is logged at startup, outermost first,
  with each middleware's order and where its position comes from (framework order, `@middleware`
  or `register_middleware`).
- **Core:** `patera.middleware.ORDER_TIERS` now lists the desktop UI API guard (`-110`).
- **Core:** the `APP_EXTENSIONS` setting names extensions to create in addition to the application
  class's `app_extensions`, as `package.module:ClassName` import strings; in the environment it is
  comma-separated or a JSON list, so each environment can list its own extensions in its `.env`
  file (`PATERA_APP_EXTENSIONS=patera.telemetry:Telemetry`). They are created after
  `app_extensions`, in the order listed, and an extension listed in both is created once. An entry
  that cannot be imported or is not an extension class stops the application with an error naming
  the entry. When a component also injects an extension from `APP_EXTENSIONS`, a warning names
  the components, since injection creates it in every environment.
- **Core:** an extension or middleware whose settings field the config class does not declare
  reads its settings from the environment: `PATERA_<NAME>__<FIELD>` variables or a JSON object in
  `PATERA_<NAME>`. Before, such variables were ignored and the model's defaults applied.
- **Core:** with `DEBUG` on, the application logs its extensions at startup, one line per
  instance, with the Patera class it builds on (`Repository`, `SqlDatabase`, `service`, ...) and
  where it came from: `app_extensions`, `APP_EXTENSIONS`, or `created on demand` (by injection or
  by another extension).

## patera 0.126.0 and extensions 0.16.0 (2026-11-13)

### Breaking changes

- **patera-joltui:** the application now owns the component endpoint. `PateraJoltui` no longer
  registers `POST /joltui/components`, and `JoltuiConfig.COMPONENTS_PATH` was removed (configuring
  it raises an error). Subclass the new `JoltuiController`, inject the interface and register one
  endpoint with the new `@dispatcher` decorator, which replaces `@post` (bare for the controller's
  path, `@dispatcher("/sub")` for a path below it, out of OpenAPI unless `open_api_spec=True`); it
  returns `await self.<interface>.dispatch(req)`. The controller's other endpoints are ordinary. The
  interface is the controller's single injected `PateraJoltui` attribute; none or several fail the
  build, as do a second `@dispatcher`, another route decorator on it or one outside a
  `JoltuiController`. Groups still come from `ComponentGroup[...]` annotations, and the dispatch
  middleware (order -102) still selects the component before CORS, database sessions and
  authentication, so group and component decorators work as before. The controller's hooks now run
  around `dispatch`. Authentication, transaction and CORS decorators on the `@dispatcher` endpoint
  or on the `JoltuiController` are ambiguous and fail the build; put them on groups or components.
  `dispatch` raises `RuntimeError` outside the `@dispatcher` endpoint. Upgrade: add a
  `JoltuiController` with a `@dispatcher` endpoint at your previous URL and delete
  `COMPONENTS_PATH`. patera-joltui 0.5.0 requires patera 0.126.0, and the core `joltui` and `all`
  extras now require patera-joltui 0.5: earlier patera-joltui releases do not work with patera
  0.126, which calls `req.endpoint` instead of `req.route_handler`.
- **Core:** any other parameter after `req` on a middleware method or a `@before_request` hook is
  a startup error. Nothing ever filled such parameters; keep those values in a local variable or
  a class attribute.

### Added

- **Core:** `req.endpoint` is the matched route's endpoint, which the application calls.
  `req.route_handler` is what middleware inspects for its decorators; a dispatch middleware may
  set it to another handler (patera-joltui sets it to the selected component). Without such a
  middleware both are the same method, so existing applications behave as before.
- **patera-telemetry 0.1.0 (new package):** OpenTelemetry for Patera. The `Telemetry` extension
  registers `TelemetryMiddleware` (order -200), which records a SERVER span named after the route
  and the `http.server.request.duration` histogram for every HTTP request, adds `trace_id` and
  `span_id` to the request's log records, continues incoming W3C trace context, and instruments
  SQLAlchemy, httpx and Redis on request (`INSTRUMENT`). With `SETUP_SDK` it creates the tracer
  and meter providers at startup (OTLP or console) and flushes them at shutdown; otherwise it uses
  the providers configured elsewhere and is a no-op without them. Client addresses, query strings,
  headers and user ids are opt-in; captured secrets are masked. `run_traced_in_background` runs
  background work in its own trace linked to the request. Install with `patera[telemetry]`;
  `patera-telemetry[all]` adds the SDK, the OTLP/HTTP exporter and the instrumentations. The
  `sqlalchemy` and `all` extras require `sqlalchemy<2.1`, because the OpenTelemetry SQLAlchemy
  instrumentation does nothing on SQLAlchemy 2.1. `patera[all]` now includes `patera-telemetry`
  (instrumentation only).
- **Core:** `req.on_finish(callback)` runs `callback(exc)` once the request is finished: its
  response sent completely, the request failed, or the client left (`exc` is the exception that
  ended it without a complete answer, otherwise None). Callbacks run after a streamed body.
- **Core:** `Headers[Model]` and `Cookies[Model]` handler parameters build models from request
  headers and cookies. A header field `x_request_id` reads `X-Request-Id` (underscores become
  hyphens, letter case is ignored); a cookie field reads the cookie of the same name. A plain
  string alias names anything else, such as `X-Forwarded-For` or `__Host-token`. A `list[...]`
  header field receives every value of a repeated header, one per header line. Errors are
  reported under the HTTP name, such as `["header", "x-request-id"]`, and OpenAPI documents
  the fields as `in: header` / `in: cookie` parameters (without `Accept`, `Content-Type` and
  `Authorization`, which OpenAPI ignores there).
- **Core:** middleware methods and `@before_request` hooks accept `Headers[Model]`,
  `Cookies[Model]` and `QueryParams[Model]` parameters after `req`, validated per request (422)
  and documented on the OpenAPI operations they apply to: every operation for middleware (opt
  out with `open_api_spec = False` on the class), the controller's operations for hooks.
  `middleware(self, req)` and `(self, req)` hooks work unchanged.

- **Core:** middleware can see every HTTP request. Requests no route matched (404, 405,
  trailing-slash redirects) and static files now pass through the middleware chain; a middleware
  runs for them only when it sets `run_on_unmatched = True` or `run_on_static = True`, so existing
  middleware, including authentication and database sessions, is skipped for them as before.
  `req.route_matched`, `req.routing_outcome` and `req.static_resource` describe the request, and
  reading `req.route_handler` on an unmatched request raises `RuntimeError`. The response to an
  unmatched request is sent in the innermost step, so it has started when `next()` returns.
- **Core:** `req.wrap_send(wrapper)` installs a wrapper around the request's ASGI send channel, to
  change or observe every response message. CORS uses it.
- **Core:** `patera.middleware.ORDER_TIERS` documents the reserved middleware orders, including
  `-200` and below for observability middleware that sees every request.

### Changed

- **Core:** the `Patera` class is split into parts in the internal `patera._app` package
  (module discovery, middleware stack, lifespan, HTTP and WebSocket dispatch, response sending,
  exception resolution, registration and CLI commands). `patera.py` shrinks from about 2,100 to
  about 1,000 lines. Every method and attribute stays on `Patera` and delegates to its part, so
  applications, extensions and subclasses that override a method behave as before.
  `BaseExtension` takes its rollback snapshot through `patera._app.snapshot`, which lists every
  registration collection in one place.
- **patera-database:** engines are created with `sqlalchemy.ext.asyncio.create_async_engine`
  looked up when connecting, so instrumentation that wraps it (patera-telemetry,
  `opentelemetry-instrument`) also traces Patera's engines.
- **Core:** CORS headers on routing errors come from the CORS middleware, which now runs for
  unmatched requests with the global settings, instead of from the application. The responses are
  unchanged. The private `Patera._routing_error_send` is removed.

### Fixed

- **Core:** trailing-slash redirects (`STRICT_SLASHES = True`) sent `Location: http:///path/`,
  with an empty host, and dropped the query string. The Location is now the corrected path with
  the request's query string, such as `/api/items/?page=2`, which clients resolve against the URL
  they requested.
- **Core:** routing errors (404, 405, 400) and a missing static page answered `HEAD` requests with
  a body. They now send the headers alone, as routed `HEAD` responses do.
- **Core:** routing-error bodies are encoded like every other JSON response: compact
  (`{"status":"error","message":"Endpoint not found"}`), with `application/json; charset=utf-8`.
  They were spaced and had no charset. The JSON itself is unchanged.
- **Core:** a 405 response lists the allowed methods sorted, in the `Allow` header and in
  `data.allowed_methods`. Their order followed a set before and could change between processes.
- **Core:** the startup banner is no longer split by log messages. Console log sinks write from a
  background queue (`ENQUEUE`), so messages logged before the banner could appear in the middle
  of it. The queue is now drained first, and the ASCII art and address box are written together
  in one block after the "started" log line. `startup_banner()` returns the block as text.

## patera 0.125.1 and extensions 0.15.1 (2026-11-05)

### Fixed

- **Core:** the coding-agent conventions written by `patera agents` (and the bundled skill
  entry point) mention `Files[...]` parameters and JSON bodies such as
  `RequestBody[list[Model]]`, not only the detailed references. The OpenAPI reference
  describes array bodies and multipart file properties.

## patera 0.125.0 and extensions 0.15.0 (2026-11-05)

### Breaking changes

- **Core:** OpenAPI response schemas are generated in Pydantic's serialization mode (what the
  server sends), request schemas in validation mode. A model whose two schemas differ gets a
  second component suffixed `Output` or `Input`. `UploadedFile` is a binary file in requests and
  its metadata object in responses.

### Added

- **Core:** `RequestBody[T]` accepts any type Pydantic validates for JSON bodies, such as
  `RequestBody[list[Model]]`; form and multipart bodies still need a model, checked at startup.
- **Core:** `Files[UploadedFile]`, `Files[list[UploadedFile]]` (optional with `| None` or a
  default), `Files[Model]` (a model of file fields, with its validators and aliases) and
  `Files[dict[str, list[UploadedFile]]]` take a multipart body's files by field name, separate
  from a `RequestBody` model of the text fields. A model with `UploadedFile` fields still
  receives fields and files together. Multipart request bodies are documented as one object with
  binary file properties.

### Fixed

- **Core:** a JSON body of `[]` or `0` is no longer replaced by `{}`.
- **Core:** text sent for an `UploadedFile` field, or several files for a single-file field, is a
  422 validation error instead of a 500.

## patera 0.124.0 and extensions 0.14.0 (2026-11-04)

### Breaking changes

- **Core:** handler model parameters declare their source with `RequestBody[Model]` or
  `QueryParams[Model]` from `patera.controller`. Both are `Annotated` aliases, so type checkers
  see a plain `Model`. A bare Pydantic model parameter is no longer filled from the body: it
  fails at registration with an error naming the annotation to add. Replace
  `data: Model` with `data: RequestBody[Model]` on `@consumes` endpoints.
- **Core:** `@consumes` only records the media type; the controller checks the Content-Type
  (415), reads the body and builds `RequestBody`/`QueryParams` models after the before-request
  hooks. A `RequestBody` without
  `@consumes`, two `RequestBody` parameters, or `@consumes` on GET fail at registration, in any
  decorator order. The `consumes_type` endpoint metadata key is gone.
- **Core:** `RequestValidationError` locations of handler parameters start with their source:
  `["body", "age"]`, `["query", "page"]`. `req.validate()` locations are unchanged.
- **JoltUI:** a component's body parameter is annotated `RequestBody[Model]`.

### Stabilization fixes

- **Core:** failed extension initialization rolls back framework registrations,
  routes, template paths and lifecycle callbacks. Injection cannot reuse an
  instance still initializing. Ordinary subclass overrides now remove inherited
  injection declarations, following the Python MRO.
- **Caching:** response caching defaults to GET/HEAD. Explicitly opt into other
  methods with `methods=("POST",)`; these keys include a request-body digest.
  Default handler keys now use module and qualified names. Update manual cache
  invalidation patterns using the former short names. `key` also accepts a
  synchronous or asynchronous function of the request.
- **Task manager:** persisted-job dispatch uses an optional stable
  `JOB_NAMESPACE`. Conflicting active managers are rejected instead of silently
  replacing another application's manager; registrations end at shutdown.
- **API interface:** standalone/CLI calls close temporary HTTP clients within
  their event loop. Lifespan calls continue to share a client. Explicit client
  access requires closing in the owning loop before switching loops.
- **Desktop:** shutdown waits for reloader children, with bounded forced cleanup
  using `psutil`. Settings tests no longer spoof the whole interpreter platform.
- **JoltUI:** structured error responses from decorators and lifecycle hooks
  preserve their status and media type. Successful component responses still
  require HTML. Brand spelling and package metadata are consistent.
- **Public API:** exported `MigrateConfig` (old private alias retained), added
  `patera[desktop-ui]`, and documented existing names and the `[all]` server bundle
  in `PUBLIC_API.md`. Desktop UI now includes author, project and maturity metadata.
- **Release verification:** explicit candidate/final versions are supported by
  the bump helper. Added isolated wheel installation checks, a browser-bootstrap
  syntax check, and a Python 3.13/3.14 CI matrix for Windows, Linux and macOS.

### Added

- **Core:** `QueryParams[Model]` builds a model from the query string, replacing
  `req.validate(Model, req.query_parameters)`. A list field accepts a single value or a
  repeated key. Each model field is documented as an OpenAPI `in: query` parameter (alias,
  required, default, constraints and description); the request body schema comes from the
  `RequestBody` model.

- **patera-database:** `SqlDatabaseConfig.SQLITE_FOREIGN_KEYS` (default `False`) runs
  `PRAGMA foreign_keys=ON` on every new SQLite connection, so `FOREIGN KEY` constraints such as
  `ON DELETE CASCADE` are enforced; SQLite leaves them off by default. Set it in the settings
  model or from the environment, for example `PATERA_MAIN_DB__SQLITE_FOREIGN_KEYS=true`. Other
  databases ignore it. Applications no longer need to override `SqlDatabase.connect()` for this.
- **patera-database:** `SqlDatabaseConfig.SQLITE_BUSY_TIMEOUT` (seconds, default `None`) runs
  `PRAGMA busy_timeout` on every new SQLite connection: how long a connection waits for another
  connection's lock before failing with "database is locked". `None` keeps the driver's default
  of 5 seconds, or a `?timeout=` in `DATABASE_URI`; a value takes precedence over both. Other
  databases ignore it, for example `PATERA_MAIN_DB__SQLITE_BUSY_TIMEOUT=10`.
- **patera-admin:** `FileInput` and `DateInput` form elements in `patera.admin.custom_elements`,
  for `Meta.custom_form_fields`. `FileInput` renders `<input type="file">` (with `accept` and a
  browser-side `max_size`); the model's admin hooks receive the chosen file as an `UploadedFile`,
  and when no file is chosen the field is not sent, so an update keeps the current value.
  `DateInput` renders a date or, with `include_time=True`, a date-and-time picker; its value is
  converted to the column's type like a generated input, and `utc=True` shows a stored UTC
  timestamp in the viewer's local time and submits it in UTC. Custom elements opt in to that
  conversion with `converts_value = True`.
- **patera-admin:** `LatexInput` form element: a textarea, or a text input with
  `multiline=False`, for text with LaTeX math, with a preview underneath that updates while the
  user types. Math goes between `$...$` or `$$...$$`, and `\$` is a literal dollar sign. The
  preview is rendered as MathML by [Temml](https://temml.org) 0.14.0 (MIT), which Admin serves
  from its own static assets (`js/vendors/temml/`) and loads only on pages with this input. The
  inner control is an ordinary form field, so it is submitted and validated with the form.

- **Core:** request observers. `app.add_request_observer(callback)` calls `callback(record)` after
  every HTTP request, including router answers (404, 405), static resources and failed requests,
  with a `patera.RequestRecord`: method, path, the matched URL rule (`/api/exams/<exam_id>`, or
  `None` when no route matched), the status sent (500 for a failure before the response started),
  the start time and the duration. An observer that raises is logged and skipped; applications
  without observers take the previous code path. `Router.path_of(endpoint)` returns an endpoint's
  URL rule.
- **patera-admin:** request statistics on the dashboard, above the logs: uptime and start time,
  requests and average requests/s, 2xx/4xx/5xx counts with their share, average and approximate
  95th-percentile response time, a stacked requests-per-second chart by status class, a response
  time chart, the busiest endpoints and the most frequent 4xx/5xx statuses with their routes, for
  the last 15 minutes, hour, 6 hours or 24 hours, refreshed every 10 seconds. Admin collects them
  in memory through a request observer (24 hours, 10-second buckets), so each worker shows its own
  requests since it started; the dashboard's own polling is not counted.
  `AdminConfig.REQUEST_STATISTICS=False` turns the collection and the section off. The data is
  served as JSON at `<ADMIN_BASE_URL>/<lang>/dashboard/stats?period=1h`.

### Fixed

- **patera-admin:** the log table's page links no longer run off the right edge when there are many
  pages. Like the records table, they show the first and last page and two pages on each side of
  the current one, with ellipses between; on small screens only the neighbouring pages and arrow
  buttons are shown, and the links wrap if space runs out. Both tables share one template macro
  (`_admin/layout/pagination.html`) and `patera.admin.pagination.page_items()`.
- **Core:** a `Response[Model]` body made of ORM objects is converted through its declared type
  as soon as the route handler returns, while the request's database sessions are still open.
  Before, it was converted when the response was sent, after `patera-database` had rolled back
  (requests without `@transactional`) or committed with `EXPIRE_ON_COMMIT=True` and closed the
  session, so reading the expired objects failed with `DetachedInstanceError` (`500`). A body that
  does not fit its type now fails inside the middleware chain, so a `@transactional` request is
  rolled back instead of committed; the answer is still `500`. Streamed bodies are not converted
  early, and relationships must be loaded eagerly. `patera.serializers.materialize()` and
  `ResponseRenderer.materialize_body()` perform the conversion.
- **patera-admin:** record dialogs no longer overflow the window: the form inside each dialog is
  now the flex column, so the header and footer stay visible and the body scrolls.
- **patera-admin:** a custom form element gets its own id in the create and update dialogs
  (`create-field-<name>`, `update-field-<name>`); both used `create-field-<name>`, and the update
  dialog's label pointed at the create form. Elements without content, such as `<input>`, are
  rendered without a closing tag.
- **patera-admin:** a model's `admin_delete()` hook can refuse a deletion by raising
  `AdminFormError`: Admin answers `422` with the first error's message, which the records table
  shows (it was a `500`).
- **patera-admin:** an unknown database or model in a records-table URL shows the Admin error page
  with `404` (rendering the page failed because the template context was missing).
- **patera-admin:** the sign-in and "unauthorized" pages load Bootstrap and its icons from the
  copies shipped with the package instead of jsDelivr, so Admin works without internet access.

## patera 0.123.6 (2026-11-02)

- Chat history summaries now start after a successful request transaction commit.
  Overlapping updates for the same chat take turns and recheck the stored history.
- The database disconnect regression test verifies that its own SQLite connection
  closes after reconnecting. Expanded the bundled coding-agent guidance.

## patera 0.123.5 (2026-10-31)

- Added request-local `flash_message(message, status=None)` on applications,
  controllers, extensions and middleware, with `flashed_messages` available in
  Jinja templates. Child contexts share messages; separate requests stay isolated.
- Clarified concrete application typing in coding-agent instructions, examples
  and documentation, and the authentication middleware loader requirements.

## patera 0.123.4 (2026-10-31)

- Updated the generated Codex and Claude instructions and bundled examples to
  require `HttpStatus` members, put application settings in `.env`, and group
  related utility functions as static methods on purpose-specific classes.

## patera 0.121.0 and extensions 0.11.0 (2026-10-12)

Every package in this release requires `patera>=0.121`. Upgrade the core and the extensions
together.

### Breaking changes

- **patera-auth:** signed cookie values carry a signing timestamp (`value|timestamp|signature`).
  Values signed by earlier versions are rejected, which signs users out once.
- **patera-caching:** Redis and SQLite keys default to the prefix `patera:<app name>:<cache name>:`
  instead of `patera:cache:` (Redis) or no prefix (SQLite), so existing cache entries are not found.
  Set `KEY_PREFIX` to keep the old keys. `BaseCacheBackend.from_configs()` takes a `namespace`
  argument, and `configure_from_app()` is gone; use `backend_class` or `from_configs()`.
- **patera-migrate:** `.pyway.conf` no longer contains connection details. The connection, including
  the password, is read from `DATABASE_URI` each time a command runs. The file stays in the migration
  directory and in `.gitignore`; regenerate it with `migrate:init` (delete the old one first) or
  remove the connection lines, because a `database_*` value left in the file overrides the URI.
- **patera-admin:** Slovenian uses the ISO code `sl` instead of `si` (URLs, `DEFAULT_LANGUAGE`).
- **patera-apiinterface:** a 4xx or 5xx response raises `ApiInterfaceResponseError` instead of being
  returned as data. Request forwarding is opt-in with `@forward_request`; method arguments fill
  `<name>` placeholders and become query parameters or the body.
- **patera-database:** `@query` methods annotated `-> None` return `None`; `-> int` on a statement
  without result rows returns the number of affected rows.
- **Core:** a settings model declared in the config class without a value (`MAIN_DB:
  SqlDatabaseConfig`) is built from the environment (and `.env`), with the model's defaults for
  the fields no variable sets; with no variable at all, from the defaults alone. A required field
  that nothing sets is reported by name (`MAIN_DB.DATABASE_URI`), instead of the whole model
  being "required".
- **Core:** Granian is no longer installed with the core package. `patera prod` needs the new
  `prod` extra: `uv add "patera[prod]"` (or `pip install "patera[prod]"`); without it, the command
  says so. The core's own dependencies are now pure Python apart from pydantic-core.
- **Core:** blank query and form values (`?q=`) are kept as `""` instead of being dropped.
- **Core:** the OpenAPI document's server is relative (`URL_PREFIX`, or `/`) instead of
  `PROTOCOL://HOST:PORT`, so Swagger's "Try it out" calls the origin that served the page.
- **Core:** `patera test` loads `.env.test` only when it exists (an explicit `--env-file` must
  exist), runs pytest without arguments by default so pytest's own configuration (`testpaths`)
  applies, and no longer has the unused `--app` option.
- **Core:** `Response.set_cookie()` raises `ValueError` for names or values a browser would change
  (spaces, `;`, `,`, quotes, backslashes, control characters) and for `SameSite=None` without
  `secure=True`.
- **Core:** a request header sent several times is combined into one comma-separated value
  (`Cookie` with `; `); use `Request.header_list()` for the separate values.
- **Core:** loggers read their settings only under the UPPER_SNAKE_CASE name of their class.
- **Core:** removed `patera.utilities.get_range_file()`, `get_file()` and `Response.send_file()`;
  use `file_response()`, which streams the file and takes a `download_name`.
- **Core:** `CORS_ALLOW_CREDENTIALS` defaults to `False`: by default no website may make
  cross-origin requests with the user's cookies. Set it to `True` together with an explicit
  `CORS_ALLOW_ORIGINS` list for a frontend on another origin.
- **patera-admin:** a signed-in user without the needed Admin permission gets 403 instead of 401
  (with `"status": "error"`), and an unknown database name gets 404.
- **Core:** the `@app_path` decorator is replaced by the `URL_PREFIX` setting (`PATERA_URL_PREFIX`),
  so the prefix can differ per environment: `@app_path("/demo")` becomes `URL_PREFIX: str = "/demo"`
  in the configuration class. The value must start with `/`; a trailing `/` is removed.
  `Patera.url_prefix` returns it, and `register_controller(with_base_path=...)` is now
  `with_url_prefix=...`.
- **Core:** invalid `@consumes` data raises `RequestValidationError` (a `BaseHttpException`):
  `422` with `{"status", "message", "data": [errors]}`, without the submitted values. Handle
  `RequestValidationError` instead of `pydantic.ValidationError`; its `errors` attribute is the list.
  A `ValidationError` raised anywhere else (handler code, data from a database or another service)
  is a server error (`500`) instead of a `422` that echoed the values. Validate query parameters and
  other client data with the new `req.validate(Model, data)`.
- **Core:** `res.json()` raises `TypeError` for `str` and `bytes`; use `text()`, or
  `bytes(data, MediaType.APPLICATION_JSON.value)` for already encoded JSON.
- **Core:** `UploadedFile.read(size)` reads like a file, from the current position onwards
  (it always returned the first bytes, so chunked readers never finished).
- **Core:** two controller classes with the same name raise `ValueError` at startup (the second was
  silently skipped). A WebSocket handler, or its controller, marked with `@login_required`,
  `@role_required` or `@transactional` raises `ValueError` at startup: middleware does not run for
  sockets, so these had no effect.
- **Core:** removed the unused `patera.request.extract_boundary()`.
- **patera-admin:** every action needs `ADMIN_CAN_ENTER` and its own permission (`VIEW`, `CREATE`,
  `EDIT`, `DELETE`); `ADMIN_CAN_ENTER` alone allowed every action. Give administrators all five.
- **patera-admin:** record forms of models without a validation schema are converted to the column
  types, and only the fields the form shows are written: a field excluded from the form can no
  longer be set by adding it to the request. An unticked checkbox sets `False`.
- **patera-taskmanager:** `@schedule_job` jobs without an `id` get `<class>.<method>` instead of a
  random id, and every declared job replaces its stored copy at startup.
- **patera-caching:** responses are cached as the bytes that are sent, and the Redis and SQLite
  backends store JSON instead of pickle. Existing entries are treated as misses.
- **Core:** dropped the unused dependencies h11, httpcore, idna, mako and markupsafe; websockets
  moved to the `dev` extra (used by the uvicorn development server). httpx and asgi-lifespan, used
  only by the test client, moved to the `testing` extra: install `patera[testing]` to use
  `patera.testing.PateraTestClient`.

### Added

- **Core:** `MAX_CONTENT_LENGTH` (default 10 MB) and the `@max_content_length` decorator; larger
  bodies get 413.
- **Core:** `BACKGROUND_TASKS_SHUTDOWN_TIMEOUT` (default 10 s): on shutdown the application waits
  for `run_in_background()` tasks before closing resources, then cancels and logs the rest.
- **Core:** `STARTUP_BANNER` setting; the startup line is always logged.
- **Core:** `patera dev` and `patera prod` resolve the address from `PATERA_HOST`/`PATERA_PORT`,
  then the config class defaults, then `localhost:3000` (dev) or `0.0.0.0:80` (prod), and the
  application reports the address actually used.
- **Core:** `patera cli` without a command name lists every command.
- **Core:** `Request.cookies`, `Request.header_list()`, `Request.query_list()`,
  `Request.form_list()`.
- **Core:** static files (and Admin static files) send `ETag`, `Last-Modified` and `Cache-Control`,
  answer conditional requests with 304, honour `If-Range`, and are always sent zero-copy.
- **Core:** NDJSON streaming with `ndjson_line()`; `SerializerRegistry.register(first=)`,
  `replace()` and `unregister()`.
- **Core:** `DuplicateRouteError` and `CircularDependencyError` with clear messages.
- **Core:** `is_async_callable()` and `wait_for_background_tasks()` utilities; `py.typed` marker.
- **Core:** `Request.validate()`, `RequestValidationError`, `ClientDisconnected` and
  `Request.response_started`.
- **patera-auth:** `role_required(..., require_all=True)` requires every listed role.
- **patera-auth:** `decode_signed_cookie(..., max_age=...)` rejects old values.
- **patera-auth:** new password hashes are `bcrypt-sha256$` + bcrypt over a SHA-256 digest, so
  passwords of any length count in full. Plain bcrypt hashes from earlier versions still verify;
  `password_hash_needs_update()` tells you when to store a new hash after a successful login.
- **patera-admin:** severity filter for log records, notifications (`admin.notify()`, the header
  bell, failed e-mail sends recorded automatically), the application and Admin versions in the
  footer, and extension discovery on every request.
- **patera-apiinterface:** `ApiInterfaceResponseError`; `-> httpx.Response` returns the raw response
  unchecked; NDJSON responses are parsed line by line; one shared HTTPX client per event loop, closed
  at shutdown (`create_client()`, `aclose()`).
- **patera-caching:** per-user cache entries by default (`per_user`, `user_cache_key()`),
  `backend_class`, `Caching.cache_name`.
- **patera-database:** `background_session()` and `SqlDatabase.session_scope()` for work outside a
  request; `SqlDatabase.work_session()` for a service's own work (the request's session in a
  `@transactional` request, its own transaction elsewhere), `request_session()` and
  `in_transactional_request()`.
- **patera-email:** `USE_SSL` (implicit TLS), HTML messages with a generated plain-text
  alternative, and `Date` and `Message-ID` headers on every message.

### Fixed

- **Core:** uploaded files are no longer altered: the body is parsed as received (part headers
  were rewritten anywhere in the body, including inside file content). Field and file names are
  decoded as UTF-8.
- **Core:** JSON bodies may contain models, lists of models, dates, UUIDs, decimals and enums
  (they failed with 500), and `Response[list[Model]]` and other generic annotations filter every
  item like `Response[Model]` does; ORM objects are accepted too. NDJSON rows are encoded the
  same way. The declared type shapes only 2xx bodies, so error bodies such as the `415` from
  `@consumes` keep their own fields.
- **Core:** `file_response(download_name=...)` writes a correct `Content-Disposition` for names in
  any language (`content_disposition()`).
- **Core:** an explicit middleware order of `0` is kept.
- **Core:** an error after a streamed or file response has started is logged and the connection is
  closed, instead of a second response being attempted.
- **Core:** a client that disconnects before its body has arrived raises `ClientDisconnected`; the
  truncated body was handled as if it were complete. No response is sent.
- **Core:** a malformed multipart body (missing or wrong boundary) answers `400` instead of `500`.
- **Core:** a form field the `@consumes` model declares as a list accepts a single value.
- **Core:** a controller property that needs a request (`current_request.user`) no longer fails
  at registration.
- **Core:** raw non-UTF-8 bytes in a query string no longer fail the request before a response.
- **Core:** CLI arguments annotated `Optional[int]` or `int | None` are converted.
- **Core:** `@produces(..., status_code)` no longer overrides an explicit `.status(HttpStatus.OK)`
  (`Response.status_set`).
- **Core:** every response of a route with CORS enabled carries `Vary: Origin`, also without an
  `Origin` header, for a refused origin and for routing errors, so shared caches keep the
  variants apart.
- **Core:** logging works again when the application's lifespan runs a second time (the shutdown
  removed the sinks for good).
- **patera-admin:** record forms of models without a validation schema failed for boolean columns
  (always) and number and date columns (PostgreSQL); records with an integer key could not be
  viewed, edited or deleted on PostgreSQL. Values and keys are converted to the column types.
- **patera-admin:** an unknown database or model on a record page answers 404, and an unknown
  e-mail sender 400, instead of 500.
- **patera-taskmanager:** a persistent job store (`SQLAlchemyJobStore`, ...) made startup fail,
  because jobs were stored as bound methods. Methods of the task manager are now stored by name
  (`run_scheduled_job`); `job_callable(job)` returns the method a job runs.
- **Core:** the missing-configuration error names the `@app(...)` decorator.
- **Core:** database sessions opened in a WebSocket handler are closed when it returns.
- **patera-database:** `session_scope()` (and `work_session()` outside `@transactional`) inside a
  request keeps the request's user and request object, leaves the request's sessions alone, and
  closes other databases' sessions opened in the block (they leaked).
- **patera-auth:** `@login_required` and `@role_required` keep a custom exception class in either
  stacking order.
- **patera-taskmanager:** jobs declared with `@schedule_job` are added again when the application's
  lifespan runs again.
- **Core:** an environment variable for one field of a nested setting
  (`PATERA_ASSISTANT__API_KEY`) keeps the other fields of the class default instead of failing
  them as missing.
- **Core:** invalid UTF-8 in a form body answers 400 instead of failing; malformed cookies are
  skipped; a file that shrinks while being sent ends the response properly; CORS headers on routing
  errors; consistent `{"status", "message", "data"}` error bodies; `run_sync_or_async()` awaits
  async callable objects and `functools.partial` objects instead of running them in a thread.
- **patera-admin:** missing task manager translations; sorting by level follows severity and line
  numbers sort numerically; unknown sort columns fall back to newest first.
- **patera-auth:** passwords longer than 72 bytes no longer raise, and a malformed stored hash no
  longer crashes the check.
- **patera-caching:** the memory backend honours per-entry durations longer than its default; SQLite
  `clear()` treats `_` and `%` in the prefix literally; Redis `clear()` refuses to run without a
  prefix.
- **patera-database:** `@query` INSERT, UPDATE and DELETE statements no longer crash.
- **patera-database:** removed `DeclarativeBaseModel.db_configs_name()`, which always raised
  `AttributeError`.
- **patera-database:** `disconnect()` forgets the session factory, so a later session reconnects
  instead of opening connections on the disposed engine that were never closed.
- **patera-migrate:** per-database command prefixes; percent-encoded credentials in the URI are
  decoded.
- **Core:** `patera test` accepts pytest options in any order (`patera test -k login -q` failed with
  "unrecognized arguments"), and a missing environment file is a one-line error instead of a
  traceback.
- **Core:** when auto-discovery finds no application because a module failed to import, the error
  names that module instead of asking for an import string.
- **Core:** routes joined from `@path("/")` and `@get("/hello")` are stored as `/hello`, not
  `//hello`.
- **patera-migrate:** `MIGRATE_SQL_MIGRATION_PREFIX`, `_SEPARATOR` and `_SUFFIXES` now take effect
  (they were ignored); files in the migration folder with another ending are skipped, and a
  misnamed migration is an error. pyway is limited to `<0.4`.
- **patera-taskmanager:** the scheduler is the single source of truth for job state; APScheduler is
  limited to version 3 (`<4`), since version 4 changes its API.

### Experimental packages

`patera-aiinterface` and `patera-desktop` are marked Alpha.

**patera-aiinterface 0.11.0:**
- The embedding libraries moved to the `augmentation` extra
  (`pip install "patera-aiinterface[augmentation]"`) and are imported only when an augmentation
  provider starts; the unused `openai` and `docstring-parser` dependencies are gone.
- One vector column type: pgvector's (`augmentation_provider.embeddings.VectorColumn`); the
  package's own `database_types.Vector` was removed.
- Removed the unused `STREAM` and `TOOL_CHOICE` settings and the `@tool` decorator. `RESPONSE_FORMAT`
  now defaults to plain text and is sent when set; `ORGANIZATION_ID`, `PROJECT_ID` and
  `MAX_RETRIES` are used; `TEMPERATURE=None` leaves the provider's default.
- The history stores the user's message without the augmentation texts, and nothing is saved when
  the call fails.
- `AUGMENTATION` settings default when not configured; the embedding model cache no longer changes
  process-wide environment variables.
- The chat pipeline lives in `AiService`: current system prompt, then the session's history, then
  the user message (with augmentation texts when used). Service providers only send messages:
  `BaseServiceProvider.complete(messages, configs)` and `stream(messages, configs)`.
- `@history` methods take an explicit `session_id` argument (`None` starts a new session, returned
  in `ChatResponse.session_id`); the route-based `@session_id` decorator was removed.
- `BaseHistoryProvider` is a small interface (`load`, `append`, `new_session_id`), and
  `SqlHistoryProvider` stores messages in its own transaction, so history works outside requests
  and needs no commit by the handler.
- The system prompt is no longer stored in the history; the current one is always sent.
- `HISTORY_LIMIT` (default 10) caps how many earlier messages are sent.
- `HISTORY_SUMMARY` (`HistorySummaryConfig`): a rolling summary of older messages is sent instead
  of them and updated in the background (one extra call every `EVERY` messages). It is stored as a
  `role="summary"` row of the messages table; `SqlHistoryProvider` supports it out of the box.
- Streaming methods are iterated directly: `async for chunk in service.method(...)`.
- Retrieved documents go in a context message before the user message (`CONTEXT_TEMPLATE`)
  instead of being pasted under the question.
- On PostgreSQL the document search is one pgvector query (closest documents by cosine distance);
  other databases compare the candidates in Python (`RETRIEVAL`: auto, database or python).
  `base_query()` limits the candidates; `add_documents()` / `add_document()` embed and store texts;
  `embed()`, `search()` and `relevant_texts()` are public.
- `REWRITE_QUERY`: with history, the model first rewrites a follow-up question into a standalone
  one for the search (`REWRITE_PROMPT`).
- `ChatMessage` has only `role` and `content` (the unused `thinking`, `name` and `tool_call_id`
  fields and the `"tool"` role are gone). Ollama reports `finish_reason="length"` for an answer cut
  off at the token limit; OpenAI answers fill `request_id`, and `created_at` is ISO 8601 text for
  both providers.
- `augmentation_provider.embeddings` keeps only `VectorColumn`; its Python distance helpers were
  removed.
- Methods without `@history` work outside a request, and a missing history or augmentation
  provider fails at startup.
- In a `@transactional` handler the SQL history and the documents use the request's session (no
  "database is locked" on SQLite; they commit or roll back with the request). A streamed answer,
  saved after the request's transaction has ended, uses a transaction of its own.
- Concurrent writes to one chat session (two quick messages, or two summary updates) no longer get
  the same position or a second summary row, also across worker processes and inside
  `@transactional` requests that commit later: each write first locks the chat session until it
  commits, with an advisory lock on PostgreSQL and the database's write lock on SQLite. That lock is
  taken before the in-process one, so a write waiting for another request's commit no longer
  deadlocks that request's next write (on PostgreSQL it waited forever). Other databases take turns
  within a process.
- `<:name>` placeholders are filled in one pass: text inserted by an argument, such as a user's
  message, can no longer pull other arguments into the prompt.
- The embedding model is loaded on first use, in a worker thread, instead of when the application
  starts (CLI commands no longer load it); `load_embedding_model()` can be overridden.
- Document search decides between pgvector and Python from the database URI, so it works before
  the database has connected (it failed with "Engine not initialized", e.g. in CLI commands).

**patera-desktop:** rewritten, with only one feature for now. The `Desktop` extension adds the CLI
command `desktop:run [dev|prod]`: it starts the application in a separate process, as `patera dev`
or `patera prod` would (on `127.0.0.1` and the `PORT` setting), shows `DESKTOP.INDEX_PAGE` (default
`/`) in a pywebview window, and stops the application when the window is closed. The launcher, the
frontend bridge, frontend tools and the `PATERA_DESKTOP_*` settings are gone, and so is the core
command `patera desktop`. `python -m patera.cli` now runs the `patera` command. `desktop:package
[folder]` packages the application as a program with PyInstaller (extra
`patera-desktop[pyinstaller]`), by default into `dist/desktop/<APP_NAME>/`: the program runs the
server in a background thread with `run_in_window(App)`, on a free port, and writes its log files to
`user_data_dir(APP_NAME)`. Before the application starts, `run_in_window` loads the installation's
settings file, `settings_file(APP_NAME)` (`settings.env` in that folder), like `.env` during
development. The package ships a PyInstaller hook so the `patera.*` extensions are found also in
editable (workspace) installs. Window settings in `DESKTOP`: `TITLE`, `WIDTH`/`HEIGHT` (1024 × 720),
`MIN_WIDTH`/`MIN_HEIGHT`, `REMEMBER_GEOMETRY` (size, position and maximized state restored at the
next start, on by default), `MAXIMIZED`, `FULLSCREEN`, `RESIZABLE`, `ON_TOP`, `CONFIRM_CLOSE`,
`BACKGROUND_COLOR`, `TEXT_SELECT` (on), `ZOOMABLE`, `PERSIST_STORAGE` (cookies and local storage
kept in the user's data folder, on by default; pywebview forgets them at every close otherwise),
`ICON` (also the spec file's default icon), `DEV_TOOLS` and `GUI`. `desktop:env` writes
`desktop.env`, the packaged program's settings: every setting the configuration declares, defaults
commented out, required ones empty. `desktop:package` bundles it, refuses to build while a required
setting is empty, and warns about values that look like secrets. The program loads environment
variables, then the installation's `settings.env`, then `desktop.env`; `${PATERA_DATA_DIR}` is the
user's data folder. `desktop:run` loads `desktop.env` under the development `.env`. A configuration
that declares `SECRET_KEY` gets a key per installation, made at the first start and kept in
`settings.env`. A packaged program reuses the port of its last start, so the page's origin and local
storage stay the same. `user_data_dir` also knows iOS (Application Support in the app's sandbox) and
Android (the app's internal storage, `$HOME`). `desktop:spec [path]` writes a PyInstaller spec file
(default `desktop.spec`) with the defaults as settings to edit (hidden imports, data files, icon,
console, one file, own entry script). The application package is copied without what running and
developing it leave there (`__pycache__`, log files, SQLite databases, `.env`, tool caches;
`PACKAGE_EXCLUDES` in the spec file). `desktop:package [folder] [spec]` builds with the spec file
when it exists, otherwise with a generated one in `build/desktop/`. patera-desktop now depends on
uvicorn.
