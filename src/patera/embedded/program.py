"""
Preparing the environment of a packaged program, before its application is
created.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

from .envfile import ensure_secret_key, load_program_env, program_app_name
from .folders import HOST, installation_port, settings_file, user_data_dir

if TYPE_CHECKING:
    from patera import Patera


@dataclass(frozen=True)
class Program:
    """One installation of a program."""

    app_name: str
    data_folder: Path
    port: int


def prepare_program(
    app_class: "type[Patera[Any]]", env_file: Path, *, log_to_data_folder: bool
) -> Program:
    """
    Sets the environment variables the application's configuration is read
    from, under the ones already set:

    - the installation's settings.env, then the program's settings file
      ``env_file`` (see envfile.py);
    - a SECRET_KEY of this installation's own, when the configuration
      declares one;
    - production mode, unless PATERA_DEBUG says otherwise;
    - with ``log_to_data_folder``, log files in the user's data folder.

    The address is always 127.0.0.1 and the installation's port, so the
    settings report the one the application really uses.
    """
    config_class = app_class._app_configs["configs"]  # type: ignore[attr-defined]
    app_name = program_app_name(config_class, env_file)
    data_folder = user_data_dir(app_name)
    installation_settings = settings_file(app_name)
    load_program_env(config_class, env_file, data_folder, installation_settings)
    ensure_secret_key(config_class, installation_settings)
    os.environ.setdefault("PATERA_DEBUG", "0")
    if log_to_data_folder:
        os.environ.setdefault(
            "PATERA_LOG_FILES__PATH", str(data_folder / "logs" / "patera.jsonl")
        )
    port = installation_port(app_name)
    os.environ["PATERA_HOST"] = HOST
    os.environ["PATERA_PORT"] = str(port)
    return Program(app_name, data_folder, port)
