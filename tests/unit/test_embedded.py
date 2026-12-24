"""
patera.embedded: what the desktop and mobile extensions share. The settings
file and the file selection are tested through patera-desktop as well.
"""

from __future__ import annotations

import asyncio
import json
import os
import socket
import subprocess
import sys
import threading
import time
import urllib.request
from typing import Any

import pytest

pytest.importorskip("uvicorn")

from patera import BaseConfig, Patera, app, on_shutdown, on_startup  # noqa: E402
from patera.embedded import BackgroundServer, prepare_program  # noqa: E402
from patera.embedded.envfile import env_text  # noqa: E402
from patera.embedded.folders import free_port  # noqa: E402


class _App:
    """A plain ASGI application that records its lifespan."""

    def __init__(self, fail: str = "") -> None:
        self.events: list[str] = []
        self.fail = fail
        self.release = threading.Event()
        self.threads: set[str] = set()

    async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
        if scope["type"] == "lifespan":
            while True:
                event = (await receive())["type"].removeprefix("lifespan.")
                self.events.append(event)
                if self.fail == event:
                    await send(
                        {"type": f"lifespan.{event}.failed", "message": "no database"}
                    )
                    return
                if self.fail == "raise":
                    raise ValueError("broken")
                scope["state"]["started"] = "yes"
                await send({"type": f"lifespan.{event}.complete"})
                if event == "shutdown":
                    return
        self.threads.add(threading.current_thread().name)
        await receive()
        if scope["path"] == "/slow":
            await asyncio.to_thread(self.release.wait, 10)
        body = scope["state"]["started"].encode()
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": body})


@pytest.fixture
def server():
    server = BackgroundServer(_App(), free_port(), thread_name="embedded-test")
    server.start()
    yield server
    server.application.release.set()
    server.stop()


def _get(server: BackgroundServer, path: str = "/") -> bytes:
    url = f"http://127.0.0.1:{server.port}{path}"
    with urllib.request.urlopen(url, timeout=15) as response:
        return response.read()


def test_the_server_runs_the_application_on_its_own_thread(server):
    assert server.running and server.answers()
    assert _get(server) == b"yes"  # the lifespan's state reaches requests
    assert server.application.threads == {"embedded-test"}
    server.stop()
    assert not server.running and not server.answers()
    assert server.application.events == ["startup", "shutdown"]
    server.stop()  # harmless


def test_pausing_closes_the_port_without_restarting_the_application(server):
    for _ in range(3):
        server.pause()
        assert not server.answers()
        server.pause()
        server.resume()
        server.resume()
        assert _get(server) == b"yes"
    server.reopen()
    assert _get(server) == b"yes"
    assert server.application.events == ["startup"]


def test_a_request_in_progress_survives_a_pause(server):
    answers: list[bytes] = []
    request = threading.Thread(target=lambda: answers.append(_get(server, "/slow")))
    request.start()
    deadline = time.monotonic() + 5
    while not server.application.threads and time.monotonic() < deadline:
        time.sleep(0.01)
    server.pause()
    server.resume()  # at once, while the old request still runs
    assert _get(server) == b"yes" and answers == []
    server.application.release.set()
    request.join(10)
    assert answers == [b"yes"]


def test_resuming_reports_a_port_taken_by_another_program(server):
    server.pause()
    with socket.socket() as other:
        if sys.platform != "win32":
            other.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        other.bind(("127.0.0.1", server.port))
        other.listen()
        with pytest.raises(OSError):
            server.resume()
    server.resume()
    assert _get(server) == b"yes"


def test_stopping_while_paused_runs_the_shutdown_methods(server):
    server.pause()
    server.stop()
    assert server.application.events == ["startup", "shutdown"]
    with pytest.raises(RuntimeError, match="not running"):
        server.resume()


@pytest.mark.parametrize("fail", ["startup", "raise"])
def test_a_failed_startup_is_reported(fail):
    server = BackgroundServer(_App(fail), free_port())
    with pytest.raises(RuntimeError, match="stopped while starting") as error:
        server.start()
    assert error.value.__cause__ is not None
    assert not server.running and not server.answers()
    server.stop()


def test_a_taken_port_is_reported():
    with socket.socket() as other:
        other.bind(("127.0.0.1", 0))
        other.listen()
        application = _App()
        server = BackgroundServer(application, other.getsockname()[1])
        with pytest.raises(RuntimeError, match="stopped while starting") as error:
            server.start()
    assert isinstance(error.value.__cause__, OSError)
    assert application.events == ["startup", "shutdown"]


class _Config(BaseConfig):
    BASE_PATH: str = __file__
    APP_NAME: str = "Embedded"
    STARTUP_BANNER: bool = False
    SECRET_KEY: str = "development"
    THEME: str = "light"


@app(__name__, configs=_Config)
class _PateraApp(Patera[_Config]):
    calls: list[str] = []

    @on_startup
    async def started(self) -> None:
        self.calls.append("startup")

    @on_shutdown
    async def stopped(self) -> None:
        self.calls.append("shutdown")


@pytest.fixture
def program_env(monkeypatch, tmp_path):
    saved = dict(os.environ)
    for name in [name for name in os.environ if name.startswith("PATERA_")]:
        monkeypatch.delenv(name)
    monkeypatch.setenv("APPDATA", str(tmp_path / "data"))
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    monkeypatch.setattr("pathlib.Path.home", lambda: tmp_path / "home")
    yield tmp_path
    os.environ.clear()
    os.environ.update(saved)


def test_preparing_a_program(program_env):
    env_file = program_env / "program.env"
    env_file.write_text("PATERA_APP_NAME=Ledger\nPATERA_THEME=dark\n")
    program = prepare_program(_PateraApp, env_file, log_to_data_folder=True)
    assert program.app_name == program.data_folder.name == "Ledger"
    environment = {
        name.removeprefix("PATERA_"): value
        for name, value in os.environ.items()
        if name.startswith("PATERA_")
    }
    key = environment.pop("SECRET_KEY")
    assert len(key) > 40 and key in (program.data_folder / "settings.env").read_text()
    logs = program.data_folder / "logs" / "patera.jsonl"
    assert environment == {
        "APP_NAME": "Ledger",
        "THEME": "dark",
        "DATA_DIR": program.data_folder.as_posix(),
        "DEBUG": "0",
        "LOG_FILES__PATH": str(logs),
        "HOST": "127.0.0.1",
        "PORT": str(program.port),
    }

    application = _PateraApp()
    _PateraApp.calls.clear()
    server = BackgroundServer(application, program.port)
    server.start()
    server.reopen()
    server.stop()
    assert _PateraApp.calls == ["startup", "shutdown"]


def test_the_settings_text_starts_with_the_extensions_comments():
    application = _PateraApp(cli_mode=True)
    lines = env_text(application, ["# Made by some:env."]).splitlines()
    assert lines[0] == "# Made by some:env."
    assert "# PATERA_THEME=light" in lines


def test_the_module_needs_neither_uvicorn_nor_desktop_packages():
    # A new interpreter, since this one may have imported them already.
    code = """
import json, sys

BLOCKED = {"uvicorn", "psutil", "webview", "PyInstaller", "toga", "briefcase"}

class Blocked:
    def find_spec(self, name, path=None, target=None):
        if name.partition(".")[0] in BLOCKED:
            raise ModuleNotFoundError(f"No module named {name!r}", name=name)

sys.meta_path.insert(0, Blocked())

import patera.embedded.envfile, patera.embedded.files
from patera.embedded import BackgroundServer
try:
    BackgroundServer(None, 1)
except RuntimeError as error:
    print(json.dumps(str(error)))
"""
    result = subprocess.run(
        [sys.executable, "-c", code], capture_output=True, text=True, timeout=60
    )
    assert result.returncode == 0, result.stderr
    assert "pip install uvicorn" in json.loads(result.stdout)
