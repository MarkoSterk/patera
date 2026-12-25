# Admin dashboard

`patera-admin` provides a web dashboard for request statistics, logs, database models, files in
the static folder, task managers and e-mail clients.

```sh
uv add "patera[admin]"
```

## Setup

The dashboard requires an [authentication](authentication.md) middleware.

```python
from patera.admin import AdminConfig, AdminInterface, admin_database


class Admin(AdminInterface):
    pass


@admin_database                     # show this database in Admin
class BlogDb(SqlDatabase):
    __db_name__ = "blog"


class Note(Base):
    ...

    class Meta(Base.Meta):
        expose_in_admin = True      # edit this model in Admin


class Config(BaseConfig):
    ...
    ADMIN: AdminConfig = AdminConfig(
        URL_FOR_FOR_LOGIN="AuthApi.login", URL_FOR_FOR_LOGOUT="AuthApi.logout",
    )
```

Register `Admin` in `app_extensions`. The dashboard is served at `/admin/<lang>/` (`en`, `de`,
`sl`, `es`), for example `/admin/en/dashboard`, plus `URL_PREFIX` when configured.

Admin looks up the extensions it manages (databases, task managers, e-mail clients) on every page
load, so their order in `app_extensions` does not matter.

## Databases and models

Admin shows a database when its `SqlDatabase` subclass is marked with `@admin_database`, or when
one of its models is exposed. A shown database has an overview page; it needs no models.

A model is managed (listed, viewed, created, edited and deleted) when its `Meta` sets
`expose_in_admin = True`. Admin finds the models through each database, so a model only has to be
imported by the application, as models are by the services or repositories that use them.

- `Meta` classes inherit: setting `expose_in_admin` on a shared base model's `Meta` exposes every
  model that extends it, and a model can set it back to `False`.
- Expose models deliberately. A model with password hashes or tokens is better edited through
  dedicated endpoints, or exposed with those columns excluded from forms and tables.
- A database that is neither marked nor has an exposed model is not shown, and its URLs answer
  404, like an unknown database.
- `patera.admin.exposed_models(database)` returns a database's exposed models.
- `Meta.order_table_by` orders a model's record list, such as `["-created_at", "title"]` (`-` for
  descending). The primary key always comes last, so pages stay stable.

### Migrations

For a database that uses [migrations](migrations.md) (`class BlogDb(SqlDatabase, Migrate)`), the
overview page lists the migration scripts with their version, description, state (applied,
pending, changed since applied, applied under another name, file missing, invalid name) and the
time each was applied, along with the current version and the number of pending scripts and
problems. Each script opens read-only. Viewing needs `ADMIN_CAN_ENTER` and `ADMIN_CAN_VIEW`.

The page does not run migrations: apply them with `patera cli migrate:migrate` as a deployment
step. Admin reads the status through the database's `migrations` attribute, so it does not
depend on `patera-migrate`; if the status cannot be read, the card shows the error instead.

## Settings

| Option | Default | Description |
| --- | --- | --- |
| `ADMIN_BASE_URL` | `"/admin"` | Base URL of the dashboard. |
| `DEFAULT_LANGUAGE` | `"en"` | `en`, `de`, `sl` or `es`. |
| `URL_FOR_FOR_LOGIN` | required | Endpoint name of your login route (the repeated `FOR` is intentional). |
| `URL_FOR_FOR_LOGOUT` | required | Endpoint name of your logout route. |
| `LOGIN_MEDIA_TYPE` | `application/json` | Media type of the login response. |
| `LOGO_URL` | `None` | Logo shown in the dashboard. |
| `SHOW_REMEMBER_ME` | `False` | Show a "remember me" option at login. |
| `SHOW_FORGOT_PASSWORD` | `False` | Show a "forgot password" option at login. |
| `REQUEST_STATISTICS` | `True` | Count requests in memory and show statistics. |
| `TRUSTED_ORIGINS` | `[]` | Other origins whose pages may send changes to Admin (see [Requests from other sites](#requests-from-other-sites)). |

Admin does not create accounts or provide an authentication policy: login and logout are routes
your application implements.

## Permissions

Users need roles from `patera.admin.Permissions`, returned by your authentication
`roles_loader`:

| Permission | Allows |
| --- | --- |
| `ADMIN_CAN_ENTER` | opening the dashboard |
| `ADMIN_CAN_VIEW` | viewing records, logs and files |
| `ADMIN_CAN_CREATE` | creating records |
| `ADMIN_CAN_EDIT` | editing records |
| `ADMIN_CAN_DELETE` | deleting records |

Each action needs `ADMIN_CAN_ENTER` together with its own permission. A user with `ENTER` and
`VIEW` can look around but not change anything. A role named `admin` does not automatically grant
these permissions.

## Requests from other sites

A page on another site can make a signed-in administrator's browser send requests to your
application (CSRF). Admin therefore rejects `POST`, `PUT`, `PATCH` and `DELETE` requests to its own
routes with `403`, and logs a warning, unless they come from the application's own origin. It needs
no token and no setup: browsers send the `Sec-Fetch-Site` and `Origin` headers themselves, and a
page cannot change them.

- `Sec-Fetch-Site` decides when it is present. Another subdomain or port is another origin.
- Browsers leave it out on plain HTTP, except on localhost. Admin then compares `Origin` with the
  `Host` header, so a reverse proxy must pass on the original `Host`, including a port that is not
  the default (`$http_host` in Nginx).
- A request with neither header does not come from a page in a current browser. Scripts and test
  clients keep working; they still need a user with the right permissions.

To send changes from pages of another origin, list it, exactly as browsers send it: scheme, host
and a port that is not the default. Wildcards are not accepted.

```python
ADMIN: AdminConfig = AdminConfig(
    ...,
    TRUSTED_ORIGINS=["https://tools.example.com"],
)
```

Every page of a listed origin can then act with the permissions of a signed-in administrator. A
page that reads the responses also needs [CORS](../guide/cors.md).

The check covers Admin's routes only. Protect your application's own changing endpoints yourself,
including the login and logout routes that Admin uses.

## Request statistics

The dashboard opens with the application's request statistics for the last 15 minutes, hour,
6 hours or 24 hours: uptime, requests per second by status class, 2xx/4xx/5xx counts, average and
95th-percentile response times, the busiest endpoints and the most frequent error statuses.
Admin counts requests in memory, so each worker process shows its own requests since it started.
Set `REQUEST_STATISTICS=False` to turn this off.

The log view reads the application's [JSON Lines log files](../guide/logging.md#log-files).

## Model forms

Form metadata derives from the model's `Meta` (`patera.database.sql.declarative_base.ModelMeta`).

Inherit from your base model's `Meta` when defining model metadata. Its settings
are class variables; explicit annotations should keep the same container types:

```python
from typing import ClassVar

class Article(Base):
    # Declare SQLAlchemy columns here.

    class Meta(Base.Meta):
        exclude_from_table: ClassVar[list[str]] = ["body"]
        custom_labels: ClassVar[dict[str, str]] = {"body": "Article text"}
```

Fields are named by the model's attributes, also where the database column has another name
(`title: Mapped[str] = mapped_column("title_text")` is `"title"` here). If a setting such as
`exclude_from_table` names the column of such a field, the application does not start, because the
field would be shown instead of hidden; the error names the attribute to use. Any other unknown name
in a model's own `Meta` is logged as a warning.

Replace lists and dictionaries in each subclass instead of mutating inherited
defaults. `ClassVar` describes their ownership to type checkers; it does not copy
the values or make them immutable.

- Record forms are validated with `Meta.create_validation_schema` / `update_validation_schema`
  when the model has them.
- Otherwise values are converted to the column types (an unticked checkbox is `False`, an empty
  optional field `None`), and only fields the form shows are written: fields in
  `exclude_from_create_form` / `exclude_from_update_form` cannot be set through a request.
- JSON columns, PostgreSQL arrays, and `dict` and `list` fields of `Meta.add_to_form` are edited as
  JSON text, such as `{"theme": "dark"}`. Text that is not valid JSON answers `422` with the place
  of the mistake. An emptied nullable column becomes `NULL`.
- Values that the database refuses are shown as form errors, naming the field where the database
  does: `409` for a duplicate value or a reference to another record, `422` for a missing value, a
  value that does not fit its column, or one that breaks a check constraint. A record that others
  refer to is not deleted and answers `409`.
- The `admin_create`, `admin_update` and `admin_delete` hooks implement application rules; raise
  `AdminFormError` from `patera.admin.form_values` for field errors.
- Use `Meta.custom_form_fields` to replace generated inputs with the
  [custom form fields](#custom-form-fields) below.

!!! warning

    Generic CRUD does not know password hashing, ownership or publication rules. Exclude
    sensitive fields, provide validation schemas, and test direct requests with forged fields and
    insufficient permissions, not only the displayed form.

## Custom form fields

Import the built-in fields from `patera.admin.custom_elements`. Set
`Meta.custom_form_fields` to a list of field instances, with each `name` matching a
model field (or a field declared in `Meta.add_to_form`).

| Field | Purpose and options |
| --- | --- |
| `TagsInput` | Tag entry: press Enter to add a tag and use its remove button to delete it. Empty and duplicate tags are ignored. Accepts `placeholder`. |
| `PasswordInput` | Masked text input that is never prefilled with a stored value. `autocomplete` defaults to `"new-password"`. |
| `SelectInput` | Single selection. `options` are a mapping of values to labels or a sequence of `(value, label)` pairs; `options_url` [loads them from an endpoint](#select-options-from-an-endpoint) instead. Submitted values use normal column-type conversion. |
| `JsonInput` | Text area for JSON that reports mistakes while typing. Accepts `rows` (default `6`) and `value`, Python data for the create form's initial value. |
| `SummernoteEditor` | Rich text editor. Configure `features`, `height`, and `upload_url`. The default features are `headings`, `font`, and `alignment`; supplying `upload_url` also enables images. |
| `FileInput` | File upload. `accept` takes MIME types or extensions, as a string or sequence; `max_size` is a limit in bytes checked by the browser. |
| `DateInput` | Date picker, or date and time with `include_time=True`. Supports `min` and `max`. With `include_time=True, utc=True`, displays timestamps in the viewer's local time and submits UTC. |
| `LatexInput` | Text with live LaTeX math preview. Multiline by default; set `multiline=False` for a single line. Supports `rows` (default `4`), `maxlength`, and `preview_label` (default `"Preview"`). |

For example, add this metadata to a model that defines `tags`, `body`, `attachment`,
`published_at`, and `formula` fields:

```python
from patera.admin.custom_elements import (
    DateInput,
    FileInput,
    LatexInput,
    SummernoteEditor,
    TagsInput,
)


class Meta(Base.Meta):
    custom_form_fields = [
        TagsInput(name="tags", placeholder="Type a tag and press Enter"),
        SummernoteEditor(name="body", height=300),
        FileInput(name="attachment", accept=[".pdf"], max_size=5 * 1024 * 1024),
        DateInput(name="published_at", include_time=True, utc=True),
        LatexInput(name="formula", multiline=False, maxlength=2000),
    ]
```

All fields accept `label`, `required`, `disabled`, and HTML customization through
`classes`, `attributes`, `data_attributes`, `aria_attributes`, and `styles`.

### Submitted values

- `PasswordInput` submits the entered text. Hash it in your admin hook before
  storage. An empty input submits an empty string; handle that explicitly in
  update hooks if it should preserve the current password. Exclude password/hash
  columns from tables and use a separate `Meta.add_to_form` field when appropriate.
- `SelectInput` restricts the visible choices, but your validation schema or admin
  hook must enforce allowed values for direct requests as well.
- `TagsInput` submits a JSON array encoded as text, such as `'["python", "web"]'`.
  Parse and validate that text in your validation schema or admin hook if the model
  stores a list. Existing values can be JSON arrays or comma-separated text.
- `SummernoteEditor` submits HTML text. An image upload requires your application
  to provide the endpoint specified by `upload_url`.
- `FileInput` passes a `patera.UploadedFile` to the admin hooks, which decide how to
  store it. When no file is selected, the field is omitted so an update preserves
  the current value. Validate uploads on the server as well; `accept` and
  `max_size` only constrain the browser.
- `DateInput` uses the normal column-type conversion for `Date`, `DateTime`, or
  string columns. `utc=True` requires `include_time=True`.
- `JsonInput` submits JSON text. Admin parses it for JSON and array columns and for `dict` and `list`
  fields of `Meta.add_to_form`; a text column stores the text as typed. Invalid JSON answers `422`.
  JSON and array columns get a plain JSON text box without it.
- `LatexInput` submits the original text and uses normal column-type conversion.
  Write inline math as `$...$`, display math as `$$...$$`, and a literal dollar
  sign as `\$`. The preview uses the bundled Temml renderer, loaded only on pages
  containing this input.

### Select options from an endpoint

With `options_url`, the browser reads the choices from your application each time the form opens, so
they can come from a table:

```python
class Meta(Base.Meta):
    custom_form_fields = [
        SelectInput(name="category_id", options_url="/api/category-options", placeholder="Choose"),
    ]


@path("/api/category-options")
class CategoryOptions(Controller["App"]):
    @get("/")
    @role_required(Permissions.ADMIN_CAN_ENTER)
    async def options(self, req: Request) -> Response:
        return req.res.json({"1": "News", "2": "Travel"})
```

- The endpoint answers with a JSON object of values and labels. Browsers sort whole-number keys of an
  object; to keep an order of your own, answer with a list of pairs: `[[2, "Travel"], [1, "News"]]`.
- Admin does not protect this endpoint. The request carries the administrator's cookies, so check
  permissions as above unless the list is public. Include the application's URL prefix in the path.
- An empty choice comes first, labelled with `placeholder`. A stored value that is not in the list
  stays selectable, so opening and saving a record never changes it silently.
- If the list cannot be loaded, the form shows `error_message` and does not submit the field: an
  update keeps the stored value.
- Give either `options` or `options_url`, not both.

### Password and select example

Declare the options directly in the model's metadata:

```python
from patera.admin.custom_elements import PasswordInput, SelectInput


class Meta(Base.Meta):
    add_to_form = {"new_password": str}
    custom_form_fields = [
        PasswordInput(name="new_password", required=False),
        SelectInput(name="status", options={"draft": "Draft", "published": "Published"}),
    ]
```

Here `status` is a model column. Consume `new_password` in the model's admin hook
and store its hash in your password column.
