# patera-admin

Admin dashboard for Patera applications: request statistics, logs, databases, files, e-mail and task managers. Part of [Patera](https://github.com/MarkoSterk/Patera), a modular async-first Python web framework.

## Installation

```sh
pip install patera-admin
# or, with uv
uv add "patera[admin]"
```

Requires Python 3.13 or newer and `patera>=0.130`.

## Usage

`patera-admin` provides a web dashboard for request statistics, logs, database models, files in the
static folder, task managers and e-mail clients. It requires an [authentication](https://github.com/MarkoSterk/Patera#authentication) middleware: users need
the roles from `patera.admin.Permissions` (`ADMIN_CAN_ENTER` plus
`ADMIN_CAN_VIEW`/`CREATE`/`EDIT`/`DELETE`).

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
    ADMIN: AdminConfig
```

```sh
# .env
PATERA_ADMIN__URL_FOR_FOR_LOGIN=AuthApi.login
PATERA_ADMIN__URL_FOR_FOR_LOGOUT=AuthApi.logout
```

The dashboard opens with the application's request statistics for the last 15 minutes, hour, 6 hours
or 24 hours: uptime, requests per second by status class, 2xx/4xx/5xx counts, average and
95th-percentile response times, the busiest endpoints and the most frequent error statuses. Admin
counts requests in memory, so each worker process shows its own requests since it started. Set
`PATERA_ADMIN__REQUEST_STATISTICS=false` to turn this off.

Admin rejects changes that pages of other sites send through an administrator's browser (CSRF). List
other origins that may send them in `TRUSTED_ORIGINS`; see
[Requests from other sites](../../docs/extensions/admin.md#requests-from-other-sites).

## Custom form fields

Use `Meta.custom_form_fields` to replace generated model inputs with fields from
`patera.admin.custom_elements`:

- `TagsInput`: tag entry, submitted as a JSON array encoded as text.
- `PasswordInput`: masked password entry, never prefilled with a stored value.
- `SelectInput`: selection from value/label options declared in model metadata.
- `SummernoteEditor`: rich text editing with configurable toolbar and image uploads.
- `FileInput`: file uploads with file-type and browser-side size constraints.
- `DateInput`: date or date-and-time selection, with optional UTC conversion.
- `LatexInput`: single-line or multiline text with live LaTeX math preview.

See the [Admin dashboard guide](../../docs/extensions/admin.md#custom-form-fields)
for configuration examples and submitted-value handling.

## License

MIT. See [LICENSE](https://github.com/MarkoSterk/Patera/blob/main/LICENSE).
