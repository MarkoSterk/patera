"""
Where an installed application keeps its data, its settings file and the
port it listens on.
"""

from __future__ import annotations

import os
import re
import socket
import sys
from pathlib import Path

#: The application only listens on this computer or phone.
HOST = "127.0.0.1"
#: File in the user's data folder with the settings of one installation.
SETTINGS_FILE_NAME = "settings.env"
#: File in the user's data folder with the port the program listened on.
PORT_FILE_NAME = "port"


_UNSAFE_NAME = re.compile(r'[<>:"/\\|?*\x00-\x1f]+')


def user_data_dir(app_name: str) -> Path:
    """
    The folder where an installed application keeps its data (logs, a
    SQLite database, ...), created if needed:

    - Windows: %APPDATA%\\<app name>
    - macOS and iOS: ~/Library/Application Support/<app name> (on iOS, in the
      app's sandbox)
    - Android: $HOME/<app name>, the app's internal storage
    - Linux: $XDG_DATA_HOME/<app name>, by default ~/.local/share/<app name>

    A packaged application's own folder may not be writable (Program Files)
    and is replaced by every update, so data belongs here.
    """
    if sys.platform == "win32":
        base = Path(os.environ.get("APPDATA") or Path.home() / "AppData" / "Roaming")
    elif sys.platform in ("darwin", "ios"):
        base = Path.home() / "Library" / "Application Support"
    elif sys.platform == "android":
        # Embedded Python (Chaquopy, which Briefcase uses) sets HOME to the
        # app's private internal storage; files there stay until uninstall.
        base = Path.home()
    else:
        base = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share")
    name = _UNSAFE_NAME.sub("_", app_name).strip(" .") or "Patera app"
    folder = base / name
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def settings_file(app_name: str) -> Path:
    """
    The settings file of an installed application:
    ``user_data_dir(app_name) / "settings.env"``. ``run_in_window`` loads it
    before the application starts, like ``.env`` during development, so it
    holds what differs per user or installation. The file uses the same
    names as environment variables (``PATERA_...``); real environment
    variables win over it. The application may create or edit it, for
    example from a settings page; changes apply at the next start.
    """
    return user_data_dir(app_name) / SETTINGS_FILE_NAME


def free_port() -> int:
    """A port on HOST that nothing listens on right now."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind((HOST, 0))
        return int(sock.getsockname()[1])


def port_is_free(port: int) -> bool:
    """Whether the server can listen on ``port`` now."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        if sys.platform != "win32":
            # As uvicorn does: a port whose last connections are still in
            # TIME_WAIT, as after the previous start, can be used again. (On
            # Windows the option would allow taking a port in use.)
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            sock.bind((HOST, port))
        except OSError:
            return False
        return True


def installation_port(app_name: str) -> int:
    """
    The port a packaged application listens on: the one it used last time,
    when it is still free, otherwise a free one, kept for the next start.

    The page's origin, http://127.0.0.1:<port>, then stays the same, and with
    it the page's local storage, which browsers keep per origin (port
    included). Cookies do not depend on the port.
    """
    path = user_data_dir(app_name) / PORT_FILE_NAME
    try:
        port = int(path.read_text(encoding="utf-8").strip())
    except (OSError, ValueError):
        port = 0
    if 1024 <= port <= 65535 and port_is_free(port):
        return port
    port = free_port()
    try:
        path.write_text(str(port), encoding="utf-8")
    except OSError:
        pass
    return port
