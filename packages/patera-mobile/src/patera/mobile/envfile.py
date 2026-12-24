"""
The app's settings file, ``mobile.env``.

An app reads no ``.env``: that file holds development values and often
secrets. ``patera cli mobile:env`` writes a mobile.env from the
configuration class, the developer edits and commits it, and the
``mobile:`` commands put it into the app. See patera.embedded.envfile for
what wins over what.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from patera.embedded import envfile as program_env

DEFAULT_ENV_FILE = "mobile.env"


def _header(app: Any) -> list[str]:
    return [
        f'# Settings of the phone app "{app.app_name}", made by "patera cli mobile:env".',
        "#",
        "# mobile:run and mobile:package put this file into the app, which loads it at",
        "# every start. The installation's settings.env wins over it; the configuration",
        "# class's defaults apply to whatever it leaves out.",
        "#",
        "# Anyone with a copy of the app can read this file: no passwords, keys or",
        "# tokens. ${PATERA_DATA_DIR} is the app's data folder on the phone, for example",
        "#   PATERA_MAIN_DB__DATABASE_URI=sqlite+aiosqlite:///${PATERA_DATA_DIR}/app.db",
        "# The app runs in production mode unless PATERA_DEBUG says otherwise.",
        "#",
        "# Commented lines show the defaults: remove the # to change one. Lines without a",
        "# value are required: there is no app until they have one.",
    ]


def env_text(app: Any) -> str:
    """A mobile.env for ``app``: its settings with their defaults, to edit."""
    return program_env.env_text(app, _header(app))


def write_env_file(app: Any, path: Path) -> Path:
    return program_env.write_env_file(app, path, _header(app))


def env_file_problem(app: Any, root: Path) -> str:
    """Why the app would not start with the project's mobile.env, or ""."""
    env_file = root / DEFAULT_ENV_FILE
    missing = program_env.missing_required(app, env_file)
    if not missing:
        return ""
    where = (
        f"Set them in {DEFAULT_ENV_FILE}"
        if env_file.is_file()
        else f"Write {DEFAULT_ENV_FILE} with 'patera cli mobile:env' and set them there"
    )
    return (
        "The app would not start: these required settings have no value: "
        f"{', '.join(missing)}. {where}."
    )


def secret_warnings(root: Path) -> list[str]:
    return [
        f"{DEFAULT_ENV_FILE} sets {name}, which looks like a secret. Anyone with a "
        "copy of the app can read it."
        for name in program_env.secret_like(root / DEFAULT_ENV_FILE)
    ]
