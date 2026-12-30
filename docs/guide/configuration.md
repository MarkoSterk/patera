# Configuration

Configuration classes inherit from `patera.BaseConfig`, a
[pydantic-settings](https://docs.pydantic.dev/latest/concepts/pydantic_settings/) model:

```python
import os

from patera import BaseConfig


class Config(BaseConfig):
    BASE_PATH: str = os.path.dirname(__file__)   # required
    SECRET_KEY: str                              # required, from PATERA_SECRET_KEY
```

The class declares the settings, and `.env` (or the environment) holds their values. Give a value in
the class only when it is computed, such as `BASE_PATH`, or a Python object, such as `REQUEST_CLASS`.

Settings are validated when the application is constructed, so set environment values before
constructing the app.

## Environment variables

Every option is read from an environment variable prefixed with `PATERA_`. Nested values use `__` as
separator. Built-in options, such as `APP_NAME` or `LOG_FILES`, are declared already and need only
their variable:

```sh
# .env
PATERA_APP_NAME="My app"
PATERA_SECRET_KEY=change-me
PATERA_DEBUG=false
PATERA_PORT=8080
PATERA_CORS_ALLOW_ORIGINS='["https://app.example.com"]'
PATERA_MAIN_DB__DATABASE_URI=postgresql+asyncpg://user:pass@db/app
```

Lists and dictionaries are written as JSON. So is `None`, for example `PATERA_LOG_FILES='{"ROTATION": null}'`; the
other fields can still have their own variables. A model that is optional inside another
settings model, such as `AiServiceConfig.AUGMENTATION`, also needs one JSON value: variables for its single
fields are ignored. For which file each command loads, see
[Running the application](../getting-started/running.md#environment-files).

## Extension and component settings

Extension, service and middleware settings are regular fields of your config class, named after
the **class** in UPPER_SNAKE_CASE: `MainDb` → `MAIN_DB`, `PublicCache` → `PUBLIC_CACHE`.
Renaming the class changes the key.

```python
from patera import BaseConfig
from patera.caching import CachingConfig


class Config(BaseConfig):
    BASE_PATH: str = os.path.dirname(__file__)
    PUBLIC_CACHE: CachingConfig
```

```sh
# .env
PATERA_PUBLIC_CACHE__DURATION=30
PATERA_PUBLIC_CACHE__MAX_SIZE=500
```

A nested dictionary is validated against the component's configuration model. Every service, extension
or middleware that declares a settings model must have its field on the config class; a missing field, `None`, or an invalid value stops the application at startup
with an error naming the field to add. A model without any fields needs no declaration. See
[Services and dependency injection](dependency-injection.md#service-configuration).

### Required settings and defaults

Declare a settings model **without a value**. It is built from the variables that are set, with the
model's defaults for the rest:

```python
class Config(BaseConfig):
    BASE_PATH: str = os.path.dirname(__file__)
    MAIN_DB: SqlDatabaseConfig    # PATERA_MAIN_DB__DATABASE_URI must be set
    DESKTOP: DesktopConfig        # every field has a default; PATERA_DESKTOP__WIDTH=1200 changes one
```

A required field that no variable sets stops the application at startup with its name
(`MAIN_DB.DATABASE_URI: Field required`). If a model does have a value in the class, that value is
its default, and variables change single fields of it.

Variables are matched to the fields that a settings model declares. A model that accepts other
settings too, such as `CachingConfig`, receives those under lower-case names, so declare your own
settings on a subclass.

## Reading configuration

- `app.configs.NAME`: typed attribute access.
- `app.get_conf("NAME", default)`: supports dotted paths into nested models and dictionaries,
  for example `app.get_conf("MAIN_DB.DATABASE_URI")` or `app.get_conf("DEFAULT_LOGGER.LEVEL")`.
- The `ConfigVar` descriptor in controllers and services:

```python
from typing import TYPE_CHECKING

from patera.injectable import ConfigVar

if TYPE_CHECKING:
    from app import App


@path("/greetings")
class GreetingApi(Controller["App"]):
    app_name: str = ConfigVar("APP_NAME")
    label: str = ConfigVar("GREETING_LABEL", "Greetings")   # with default
```

`ConfigVar` reads settings through the application lookup path; it does not declare a required
Pydantic field.

## Built-in options

The most important built-in options are `BASE_PATH`, `APP_NAME`, `VERSION`, `DEBUG`, `HOST`,
`PORT`, `URL_PREFIX`, `MAX_CONTENT_LENGTH` and the `CORS_*`, `OPEN_API*`, `TEMPLATES_*` and
`STATIC_*` groups. The complete table with defaults is in the
[configuration reference](../reference/configuration.md).

!!! tip "Use the model, not guesses"

    `patera.configuration_base.BaseConfig` is the source of truth for exact field names and
    defaults. See the [API reference](../reference/api/patera.md#patera.BaseConfig).
