"""
The packaged program's settings file, ``desktop.env``.

A packaged program reads no ``.env``: that file holds development values
and often secrets. Its settings come from the configuration class and from
``desktop.env``, a file in the project that ``patera cli desktop:env``
writes from the configuration class, the developer edits and commits, and
``desktop:package`` bundles into the program. At every start the program
loads, each over the next:

1. real environment variables;
2. the installation's ``settings.env`` in the user's data folder;
3. the bundled ``desktop.env``;
4. the configuration class's defaults.

``${PATERA_DATA_DIR}`` in the files is the user's data folder, for paths
such as a SQLite database. ``desktop:run`` loads ``desktop.env`` too, under
the development ``.env``, so the window looks as it will in the program.
"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

from patera.embedded import envfile as program_env
from patera.embedded.envfile import (
    DATA_DIR_VARIABLE,
    ENV_PREFIX,
    SECRET_NAME,
    SKIPPED_SETTINGS,
    Setting,
    ensure_secret_key,
    env_value,
    load_program_env,
    missing_required,
    own_settings,
    program_app_name,
    secret_like,
    settings,
)

__all__ = [
    "DATA_DIR_VARIABLE",
    "DEFAULT_ENV_FILE",
    "ENV_PREFIX",
    "SECRET_NAME",
    "SKIPPED_SETTINGS",
    "Setting",
    "bundled_env_file",
    "ensure_secret_key",
    "env_text",
    "env_value",
    "load_program_env",
    "missing_required",
    "own_settings",
    "program_app_name",
    "secret_like",
    "settings",
    "write_env_file",
]

#: The program's settings file, next to desktop.spec in the project.
DEFAULT_ENV_FILE = "desktop.env"


def _header(app: Any) -> list[str]:
    return [
        f'# Settings of the packaged program "{app.app_name}", made by "patera cli desktop:env".',
        "#",
        "# desktop:package bundles this file into the program, which loads it at every",
        "# start. Environment variables, then the installation's settings.env, win over",
        "# it; the configuration class's defaults apply to whatever it leaves out.",
        "# desktop:run loads it too, under the development .env.",
        "#",
        "# Anyone with a copy of the program can read this file: no passwords, keys or",
        "# tokens. ${PATERA_DATA_DIR} is the user's data folder, for example",
        "#   PATERA_MAIN_DB__DATABASE_URI=sqlite+aiosqlite:///${PATERA_DATA_DIR}/app.db",
        "# The program runs in production mode unless PATERA_DEBUG says otherwise.",
        "#",
        "# Commented lines show the defaults: remove the # to change one. Lines without a",
        "# value are required: desktop:package refuses to build until they have one.",
    ]


def env_text(app: Any) -> str:
    """A desktop.env for ``app``: its settings with their defaults, to edit."""
    return program_env.env_text(app, _header(app))


def write_env_file(app: Any, path: Path) -> Path:
    return program_env.write_env_file(app, path, _header(app))


def bundled_env_file() -> Path:
    """desktop.env as the program finds it: bundled, or in the current folder."""
    base = (
        Path(getattr(sys, "_MEIPASS", ""))
        if getattr(sys, "frozen", False)
        else Path.cwd()
    )
    return base / DEFAULT_ENV_FILE
