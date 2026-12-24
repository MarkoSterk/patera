"""
``mobile.toml``: what the stores and the phone's system need to know about
the app. ``patera cli mobile:config`` writes one to edit and commit.
"""

from __future__ import annotations

import json
import keyword
import re
import sys
import tomllib
from pathlib import Path
from typing import Any, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

DEFAULT_CONFIG_FILE = "mobile.toml"

#: "com.example.notes": lowercase, because Android and iOS disagree on case.
IDENTIFIER = re.compile(
    r"[a-z][a-z0-9]*(-[a-z0-9]+)*(\.[a-z][a-z0-9]*([_-][a-z0-9]+)*)+"
)

#: What Briefcase translates for both systems.
Permission = Literal[
    "bluetooth",
    "camera",
    "microphone",
    "coarse_location",
    "fine_location",
    "background_location",
    "photo_library",
]

#: Briefcase settings patera-mobile makes itself.
RESERVED = ("sources", "app_name", "formal_name", "bundle", "version", "build", "icon")


class MobileProject(BaseModel):
    """The content of mobile.toml."""

    model_config = ConfigDict(extra="forbid")

    identifier: str
    name: Optional[str] = None
    version: Optional[str] = None
    build: int = Field(1, ge=1, le=99)
    description: Optional[str] = None
    author: Optional[str] = None
    icon: Optional[str] = None
    requirements: list[str] = []
    wheels: list[str] = []
    excludes: list[str] = []
    permissions: dict[Permission, str] = {}
    briefcase: dict[str, Any] = {}

    @field_validator("identifier")
    @classmethod
    def _identifier(cls, value: str) -> str:
        if not IDENTIFIER.fullmatch(value):
            raise ValueError(
                "must be a domain name of yours in reverse and a name for the app, "
                'in lowercase, for example "com.example.notes"'
            )
        module = value.rsplit(".", 1)[-1].replace("-", "_")
        if keyword.iskeyword(module) or module in sys.stdlib_module_names:
            raise ValueError(
                f"the last part names the app's main module, and {module!r} is "
                f'taken by Python; use for example "{value}app"'
            )
        return value

    @field_validator("version")
    @classmethod
    def _version(cls, value: Optional[str]) -> Optional[str]:
        # The App Store accepts nothing else, and Android's version code is
        # calculated from it.
        if value is not None and not re.fullmatch(r"\d+(\.\d+){0,2}", value):
            raise ValueError('must be one to three numbers, for example "1.2.0"')
        return value

    @field_validator("briefcase")
    @classmethod
    def _briefcase(cls, value: dict[str, Any]) -> dict[str, Any]:
        for table in (value, value.get("android"), value.get("iOS")):
            for name in RESERVED:
                if isinstance(table, dict) and name in table:
                    raise ValueError(
                        f"{name} cannot be set here; patera-mobile sets it"
                    )
        return value

    @property
    def app_name(self) -> str:
        return self.identifier.rsplit(".", 1)[-1]

    @property
    def bundle(self) -> str:
        return self.identifier.rsplit(".", 1)[0]

    @property
    def module(self) -> str:
        """The app's main module, which Briefcase names after the identifier."""
        return self.app_name.replace("-", "_")


def read_project(path: Path) -> MobileProject:
    if not path.is_file():
        raise FileNotFoundError(
            f"There is no {path}. Write one with 'patera cli mobile:config' and set "
            "the app's identifier in it."
        )
    try:
        with path.open("rb") as file:
            return MobileProject.model_validate(tomllib.load(file))
    except tomllib.TOMLDecodeError as error:
        raise ValueError(f"{path} is not a valid TOML file: {error}") from error
    except ValidationError as error:
        problems = [
            f"  {'.'.join(str(part) for part in item['loc'])}: "
            f"{item['msg'].removeprefix('Value error, ')}"
            for item in error.errors()
        ]
        raise ValueError("\n".join([f"{path} has mistakes:", *problems])) from error


def toml_value(value: Any) -> str:
    """``value`` in TOML. JSON strings are TOML strings too."""
    if isinstance(value, dict):
        items = ", ".join(
            f"{json.dumps(k)} = {toml_value(v)}" for k, v in value.items()
        )
        return f"{{ {items} }}" if items else "{}"
    if isinstance(value, (list, tuple)):
        return "[" + ", ".join(toml_value(item) for item in value) + "]"
    if isinstance(value, str):
        return json.dumps(value, ensure_ascii=False).replace("\x7f", "\\u007f")
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return repr(value)
    return str(value)  # dates


def config_text(app: Any) -> str:
    """A mobile.toml for ``app``, to edit."""
    slug = re.sub(r"[^a-z0-9]+", "", str(app.app_name).lower()) or "app"
    if not slug[0].isalpha():
        slug = f"app{slug}"
    if keyword.iskeyword(slug) or slug in sys.stdlib_module_names:
        slug = f"{slug}app"
    return f'''\
# The Android and iOS app "{app.app_name}", made by "patera cli mobile:config".
# Commented lines show the defaults or examples: remove the # to change one.

# The app's name in the stores and on the phone, forever: a domain name of yours
# in reverse, then a name for the app. Change it before you give the app to anyone.
identifier = "com.example.{slug}"

# The name under the icon. Default: APP_NAME.
# name = {toml_value(str(app.app_name))}

# One to three numbers. Default: VERSION. Stores refuse a version and build
# number they have seen before; count build up for every upload.
# version = "1.0.0"
# build = 1

# description = "What the app does"
# author = "Your name"

# The icon: a square PNG image, 1024 pixels wide or more, without transparency
# (needs "pip install pillow"). Or the start of the names of images you made in
# every size, as Briefcase describes, such as "icons/app" for icons/app-1024.png.
# icon = "icon.png"

# The app installs what the project's pyproject.toml or requirements.txt lists,
# without patera-desktop, servers and development tools. More for the phone only:
# requirements = ["some-package>=1.0"]

# Phone builds of packages with compiled code, when neither PyPI nor
# patera-mobile has them: files, or https addresses with #sha256=... at the end.
# wheels = ["wheels/some_package-1.0-cp313-cp313-android_24_arm64_v8a.whl"]

# Files and folders of the application's package that are not copied, besides
# logs, SQLite databases, .env files and caches: names, or paths with a "/".
# excludes = ["static/uploads"]

# What the app asks the user to allow, and why.
# [permissions]
# camera = "To scan the code on a ticket."

# Any other setting of Briefcase, for both systems or for one of them.
# [briefcase.android]
# min_os_version = "26"
# [briefcase.iOS]
# info.UIRequiresFullScreen = true
'''


def write_config_file(app: Any, path: Path) -> Path:
    if path.exists():
        raise FileExistsError(
            f"{path} already exists. Delete it (or give another path) to make a new one."
        )
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(config_text(app), encoding="utf-8")
    return path
