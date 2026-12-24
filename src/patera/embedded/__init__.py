"""
What Patera's desktop and mobile extensions share: running an application
inside a program that is installed on the user's own computer or phone.

- ``folders``: the user's data folder and the port kept between starts;
- ``envfile``: the settings file a program ships with, and its own secret key;
- ``program``: preparing the environment before the application is created;
- ``server``: uvicorn on a background thread;
- ``files``: which of the application's files go into the program.

For extension authors: applications use patera-desktop or patera-mobile.
Uvicorn is not a dependency of the core, so the extensions that run the
server require it themselves.
"""

from .folders import HOST, installation_port, settings_file, user_data_dir
from .program import Program, prepare_program
from .server import BackgroundServer

__all__ = [
    "HOST",
    "BackgroundServer",
    "Program",
    "installation_port",
    "prepare_program",
    "settings_file",
    "user_data_dir",
]
