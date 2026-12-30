"""
patera-mobile on the phone, as far as it can be tested without one: who may
reach the application, one server per process, the background, and the
screen's logic with a stand-in for Toga.
"""

from __future__ import annotations

import importlib
import json
import os
import sys
import types
import urllib.error
import urllib.request
from http.cookies import SimpleCookie
from typing import Any

import pytest

pytest.importorskip("patera.mobile")

from patera.embedded.folders import free_port  # noqa: E402
from patera.mobile import MobileConfig, runtime  # noqa: E402
from patera.mobile.access import COOKIE_NAME, REFUSED_MARK, START_PATH, AccessGuard  # noqa: E402

pytestmark = pytest.mark.integration


# ---- access -----------------------------------------------------------------------


class _Inner:
    """The guarded application: echoes what reaches it."""

    def __init__(self) -> None:
        self.scopes: list[dict[str, Any]] = []
        self.failing: set[str] = set()

    async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
        self.scopes.append(scope)
        if scope["type"] == "websocket":
            await send({"type": "websocket.accept"})
            return
        status = 500 if scope["path"] in self.failing else 200
        await send({"type": "http.response.start", "status": status, "headers": []})
        await send({"type": "http.response.body", "body": b"inside", "more_body": True})
        await send({"type": "http.response.body", "body": b"!"})


class _Browser:
    """Sends requests to the guard and keeps its cookie, as a web view does."""

    def __init__(self, guard: AccessGuard) -> None:
        self.guard = guard
        self.cookies = ""
        self.set_cookie = ""

    async def request(self, url: str, kind: str = "http", method: str = "GET"):
        path, _, query = url.partition("?")
        headers = [(b"host", b"127.0.0.1"), (b"accept", b"*/*")]
        if self.cookies:
            headers.append((b"cookie", self.cookies.encode()))
        scope = {
            "type": kind,
            "path": path,
            "query_string": query.encode(),
            "headers": headers,
        }
        if kind == "http":
            scope["method"] = method
        sent: list[dict[str, Any]] = []

        async def send(message: Any) -> None:
            sent.append(message)

        async def receive() -> Any:
            return {"type": "websocket.connect"}

        await self.guard(scope, receive, send)
        if kind == "websocket":
            return sent
        start, *bodies = sent
        assert [m["type"] for m in sent].count("http.response.start") == 1
        found = {name.decode(): value.decode() for name, value in start["headers"]}
        if "set-cookie" in found:
            self.set_cookie = found["set-cookie"]
            self.cookies = self.set_cookie.split(";")[0]
        body = b"".join(message["body"] for message in bodies)
        return start["status"], found.get("location"), body


@pytest.fixture
def guard():
    return AccessGuard(_Inner(), "/app/")


async def test_everything_is_refused_without_the_cookie(guard):
    other = _Browser(guard)
    for url in ("/", "/app/", "/static/app.js", "/openapi.json", START_PATH):
        status, _, body = await other.request(url)
        assert status == 403 and REFUSED_MARK.encode() in body
    assert (await other.request("/api", method="POST"))[0] == 403
    refused = await other.request("/live", kind="websocket")
    assert refused == [{"type": "websocket.close", "code": 1008}]
    for cookie in (f"{COOKIE_NAME}=", f"{COOKIE_NAME}=wrong", f"x{COOKIE_NAME}=1"):
        other.cookies = cookie
        assert (await other.request("/"))[0] == 403
    assert guard._application.scopes == []


async def test_the_start_address_works_once(guard):
    address = guard.start_path()
    view, other = _Browser(guard), _Browser(guard)
    assert await view.request(address) == (303, "/app/", b"")
    morsel = SimpleCookie(view.set_cookie)[COOKIE_NAME]
    assert morsel["httponly"] and morsel["samesite"] == "Strict"
    assert morsel["path"] == "/" and morsel["domain"] == ""
    key = address.partition("key=")[2]
    assert morsel.value != key and len(morsel.value) >= 32 and len(key) >= 32

    assert await view.request("/app/") == (200, None, b"inside!")
    assert await view.request("/live", kind="websocket") == [
        {"type": "websocket.accept"}
    ]
    # Used, wrong and absent keys.
    for url in (address, f"{START_PATH}?key=", f"{START_PATH}?key=é", START_PATH):
        assert (await other.request(url))[0] == 403
    # The app's own web view may come back to it, for example on a reload.
    assert (await view.request(address))[:2] == (303, "/app/")


async def test_a_new_web_view_can_be_let_in_later(guard):
    first, second = _Browser(guard), _Browser(guard)
    await first.request(guard.start_path())
    assert (await second.request(guard.start_path("/app/notes?id=1#top")))[1] == (
        "/app/notes?id=1#top"
    )
    assert (await first.request("/app/"))[0] == 200
    assert (await second.request("/app/"))[0] == 200


async def test_unused_start_addresses_do_not_pile_up(guard):
    addresses = [guard.start_path() for _ in range(20)]
    assert (await _Browser(guard).request(addresses[0]))[0] == 403
    assert (await _Browser(guard).request(addresses[-1]))[0] == 303


async def test_the_application_does_not_see_the_cookie_or_the_key(guard):
    view = _Browser(guard)
    await view.request(guard.start_path())
    secret = view.cookies.partition("=")[2]
    await view.request("/app/")
    view.cookies = f"theme=dark; {view.cookies}; lang=sl"
    await view.request("/app/")
    scopes = guard._application.scopes
    assert secret not in repr(scopes) and START_PATH not in repr(scopes)
    assert [dict(s["headers"]).get(b"cookie") for s in scopes] == [
        None,
        b"theme=dark; lang=sl",
    ]


async def test_a_restored_page_that_fails_leads_to_the_index_page(guard):
    guard._application.failing = {"/app/gone away"}
    view = _Browser(guard)
    _, location, _ = await view.request(guard.start_path("/app/gone%20away?x=1"))
    assert location == "/app/gone%20away?x=1"
    assert await view.request("/app/gone away?x=1") == (303, "/app/", b"")
    # Only right after the start; later the page's own error shows.
    assert (await view.request("/app/gone away"))[0] == 500


async def test_the_lifespan_is_passed_on(guard):
    seen = []

    async def application(scope: Any, receive: Any, send: Any) -> None:
        seen.append(scope["type"])

    guard._application = application
    await guard({"type": "lifespan"}, None, None)
    assert seen == ["lifespan"]


# ---- settings ---------------------------------------------------------------------


@pytest.mark.parametrize("page", ["https://example.com/", "//example.com"])
def test_the_index_page_is_a_path_of_the_application(page):
    with pytest.raises(ValueError, match="path of the application"):
        MobileConfig(INDEX_PAGE=page)


# ---- one application per process ----------------------------------------------------


PHONE_APP = {
    "server.py": """
from patera import BaseConfig, Patera, app, on_shutdown, on_startup
from patera.mobile import Mobile, MobileConfig

CALLS = []


class Config(BaseConfig):
    BASE_PATH: str = __file__
    APP_NAME: str = "Phone"
    STARTUP_BANNER: bool = False
    SECRET_KEY: str  # made at the first start
    MOBILE: MobileConfig = MobileConfig(INDEX_PAGE="/home")


@app(__name__, configs=Config)
class App(Patera):
    app_extensions = [Mobile]

    @on_startup
    async def started(self):
        CALLS.append("startup")

    @on_shutdown
    async def stopped(self):
        CALLS.append("shutdown")


class Broken(App):
    @on_startup
    async def fail(self):
        raise RuntimeError("no database")
""",
    "api/__init__.py": "",
    "api/home_api.py": """
from patera import Request, Response
from patera.controller import Controller, get, path


@path("/")
class Home(Controller):
    @get("/home")
    async def index(self, req: Request) -> Response:
        return req.res.text("phone home")

    @get("/notes")
    async def notes(self, req: Request) -> Response:
        return req.res.text("notes")
""",
}


@pytest.fixture
def phone(make_app, monkeypatch, tmp_path):
    """A module with an application, in an environment like a phone's."""
    saved = dict(os.environ)
    for name in [name for name in os.environ if name.startswith("PATERA_")]:
        monkeypatch.delenv(name)
    monkeypatch.setenv("APPDATA", str(tmp_path / "data"))
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    monkeypatch.setattr("pathlib.Path.home", lambda: tmp_path / "home")
    # Phones have no log queue. Here it could also stop the tests: once a
    # captured stderr is closed, nothing empties the queue any more.
    monkeypatch.setenv("PATERA_DEFAULT_LOGGER__ENQUEUE", "false")
    monkeypatch.setenv("PATERA_LOG_FILES__ENQUEUE", "false")
    monkeypatch.setattr(runtime, "_runtime", None)
    name, _ = make_app.package(PHONE_APP)
    module = importlib.import_module(f"{name}.server")
    runtimes: list[runtime.PhoneRuntime] = []

    def start(app_class: Any = module.App, wait: bool = True):
        phone = runtime.PhoneRuntime(app_class, tmp_path / "mobile.env")
        runtimes.append(phone)
        started = phone.start()
        if wait:
            started.result(20)
        return phone

    yield types.SimpleNamespace(
        module=module, start=start, folder=tmp_path, monkeypatch=monkeypatch
    )
    for started in runtimes:
        if started._server is not None:
            started._server.stop()
    os.environ.clear()
    os.environ.update(saved)


class _View:
    """A web view with a cookie jar of its own."""

    def __init__(self) -> None:
        self.opener = urllib.request.build_opener(
            urllib.request.HTTPCookieProcessor(), urllib.request.ProxyHandler({})
        )

    def open(self, url: str) -> tuple[int, str, str]:
        try:
            with self.opener.open(url, timeout=10) as response:
                return response.status, response.url, response.read().decode()
        except urllib.error.HTTPError as error:
            return error.code, error.url or url, error.read().decode()


def test_the_application_starts_on_the_index_page(phone):
    (phone.folder / "mobile.env").write_text("PATERA_MOBILE__TITLE=From the file\n")
    started = phone.start(wait=False)
    assert started.configs.TITLE == "From the file"  # known before it has started
    assert started.start() is started.start()
    started.start().result(20)
    assert started.application.configs.PORT == int(started.origin.rpartition(":")[2])
    assert len(started.application.configs.SECRET_KEY) >= 40
    assert started.dev_tools is False

    view = _View()
    assert view.open(started.start_url()) == (
        200,
        started.origin + "/home",
        "phone home",
    )
    assert view.open(started.origin + "/notes")[0] == 200
    assert _View().open(started.origin + "/home")[0] == 403
    assert phone.module.CALLS == ["startup"]


def test_neither_the_key_nor_the_cookie_is_logged(phone):
    started = phone.start()
    view = _View()
    address = started.start_url()
    view.open(address)
    view.open(started.origin + "/notes")
    started._server.stop()  # writes the logs out
    logs = list(started._program.data_folder.glob("logs/*"))
    text = "".join(path.read_text(encoding="utf-8") for path in logs)
    assert "/notes" in text
    assert address.partition("key=")[2] not in text
    assert started._guard._session not in text and COOKIE_NAME not in text


def test_a_failed_start_is_reported(phone):
    started = phone.start(phone.module.Broken, wait=False)
    with pytest.raises(RuntimeError, match="stopped while starting"):
        started.start().result(20)


def test_android_keeps_the_port_open_in_the_background(phone):
    phone.monkeypatch.setattr(sys, "platform", "android")
    started = phone.start()
    view = _View()
    view.open(started.start_url())
    started.hide()
    assert view.open(started.origin + "/notes")[0] == 200
    # The system took the socket away.
    started._server.pause()
    assert started.show() is True
    assert view.open(started.origin + "/notes")[0] == 200
    assert phone.module.CALLS == ["startup"]


def test_ios_closes_the_port_in_the_background(phone):
    phone.monkeypatch.setattr(sys, "platform", "ios")
    started = phone.start()
    origin, view = started.origin, _View()
    view.open(started.start_url())
    for _ in range(3):
        started.hide()
        assert not started._server.answers()
        started.hide()
        assert started.show() is True
        assert started.origin == origin
        assert view.open(origin + "/notes")[0] == 200  # still let in
    assert phone.module.CALLS == ["startup"]


def test_leaving_the_app_while_it_starts(phone):
    phone.monkeypatch.setattr(sys, "platform", "ios")
    started = phone.start(wait=False)
    started.hide()
    started.start().result(20)
    started.after_start()
    assert not started._server.answers()
    assert started.show() is True
    assert started._server.answers()


def test_a_port_taken_while_hidden_is_replaced(phone):
    import socket

    phone.monkeypatch.setattr(sys, "platform", "ios")
    started = phone.start()
    origin = started.origin
    started.hide()
    with socket.socket() as other:
        if os.name != "nt":
            other.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        other.bind(("127.0.0.1", started._server.port))
        other.listen()
        assert started.show() is False
    assert started.origin != origin
    assert _View().open(started.start_url())[0] == 200
    port_file = started._program.data_folder / "port"
    assert port_file.read_text() == started.origin.rpartition(":")[2]


def test_the_page_is_restored_at_the_next_start(phone):
    first = phone.start()
    page_file = first._program.data_folder / "page"
    first.remember(first.origin + "/notes?id=7#end")
    first.remember(first._guard and first.start_url())  # not a page
    first.remember("https://example.com/")
    first.remember(None)
    assert page_file.read_text() == "/notes?id=7#end"
    port = first.origin.rpartition(":")[2]
    first._server.stop()

    second = phone.start()
    assert second.origin.rpartition(":")[2] == port
    # Removed until the page has loaded: it may be what ended the app.
    assert not page_file.exists()
    status, url, body = _View().open(second.start_url())
    assert (status, body) == (200, "notes") and "/notes?id=7" in url
    second.remember(url)
    assert page_file.read_text().startswith("/notes?id=7")
    second.remember(second.origin + "/missing")
    second._server.stop()

    third = phone.start()
    assert _View().open(third.start_url())[1:] == (third.origin + "/home", "phone home")


def test_restoring_pages_can_be_turned_off(phone):
    phone.monkeypatch.setenv("PATERA_MOBILE__RESTORE_PAGE", "false")
    started = phone.start()
    started.remember(started.origin + "/notes")
    assert not (started._program.data_folder / "page").exists()
    # A screen that Android recreates still shows the same page.
    assert _View().open(started.start_url())[2] == "notes"


@pytest.mark.parametrize("page", ["//example.com/", "/\\example.com", "https://x", ""])
def test_a_page_outside_the_application_is_not_restored(phone, page):
    started = phone.start()
    data_folder = started._program.data_folder
    started._server.stop()
    (data_folder / "page").write_text(page)
    again = phone.start()
    assert _View().open(again.start_url())[1] == again.origin + "/home"


def test_own_addresses(phone):
    started = phone.start()
    origin = started.origin
    assert started.is_own(origin) and started.is_own(origin + "/a?b")
    port = origin.rpartition(":")[2]
    for url in (
        "about:blank",
        "https://example.com/",
        f"https://127.0.0.1:{port}/",
        f"http://localhost:{port}/",
        f"http://127.0.0.1:{free_port()}/",
        f"http://127.0.0.1:{port}@example.com/",
        "http://127.0.0.1:bad/",
        "mailto:a@example.com",
    ):
        assert not started.is_own(url), url


def test_where_links_lead(phone):
    started = phone.start()
    for url in (started.origin + "/notes", "about:blank", "about:srcdoc", "blob:x"):
        assert started.place_of(url) == "here", url
    for url in ("https://example.com/", "HTTP://a.b/", "mailto:a@b.c", "tel:123"):
        assert started.place_of(url) == "outside", url
    for url in ("myapp://x", "file:///etc/hosts", "intent://x", "javascript:1", ""):
        assert started.place_of(url) == "nowhere", url


@pytest.mark.parametrize(
    ("color", "light"),
    [("#FFFFFF", True), ("#eef1f6", True), ("#000000", False), ("#1a237e", False)],
)
def test_light_backgrounds_get_dark_status_icons(color, light):
    assert runtime.is_light(color) is light


@pytest.mark.parametrize(
    ("bottom", "keyboard", "covered"),
    [
        (2274, 0, 0),
        (2274, 900, 774),  # above a navigation bar of 126
        (2400, 900, 900),
        (1500, 900, 0),  # the system made the view smaller
        (2500, 0, 0),
    ],
)
def test_the_page_ends_above_the_keyboard(bottom, keyboard, covered):
    assert runtime.covered_height(2400, bottom, keyboard) == covered


# ---- the screen, with a stand-in for Toga -------------------------------------------


@pytest.fixture
def screen(phone, monkeypatch):
    """The screen module on a stand-in Toga; posted callbacks run on demand."""

    class Future:
        def __init__(self, result: Any) -> None:
            self.value = result

        def add_done_callback(self, callback: Any) -> None:
            callback(self)

        def cancelled(self) -> bool:
            return False

        def exception(self) -> None:
            return None

        def result(self) -> Any:
            return self.value

    class Loop:
        def __init__(self) -> None:
            self.posted: list[Any] = []

        def call_soon_threadsafe(self, callback: Any, *args: Any) -> None:
            self.posted.append((callback, args))

    class App:
        def __init__(self) -> None:
            self.loop = Loop()

        def main_loop(self) -> None:
            self.startup()  # type: ignore[attr-defined]

    class Window:
        def __init__(self, title: Any = None, on_hide: Any = None, on_show: Any = None):
            self.title, self.on_hide, self.on_show = title, on_hide, on_show
            self.content: Any = None

        def show(self) -> None:
            pass

    class WebView:
        def __init__(self, on_webview_load: Any = None, style: Any = None, **_: Any):
            self.on_webview_load = on_webview_load
            self.url: Any = None
            self.refused = False
            self.html = ""

        def evaluate_javascript(self, script: str) -> Any:
            return types.SimpleNamespace(future=Future(self.refused))

        def set_content(self, url: str, content: str) -> None:
            self.html = content

    toga = types.ModuleType("toga")
    toga.App, toga.Window, toga.WebView = App, Window, WebView  # type: ignore[attr-defined]
    toga.MainWindow = type("MainWindow", (Window,), {})  # type: ignore[attr-defined]
    toga.Box = lambda **_: "box"  # type: ignore[attr-defined]
    toga.style = types.SimpleNamespace(Pack=lambda **values: values)  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "toga", toga)
    monkeypatch.delitem(sys.modules, "patera.mobile.screen", raising=False)
    module = importlib.import_module("patera.mobile.screen")
    monkeypatch.setattr(module, "_platform", lambda: None)

    def show(app_class: Any = phone.module.App) -> Any:
        module.show(app_class, phone.folder / "mobile.env")
        return module.PhoneApp.current

    def run(app: Any) -> None:
        """Lets the app's event loop run what was posted."""
        runtime._runtime.start().exception(20)  # type: ignore[union-attr]
        for callback, args in app.loop.posted:
            callback(*args)
        app.loop.posted.clear()

    yield types.SimpleNamespace(module=module, show=show, run=run, phone=phone)
    if runtime._runtime is not None and runtime._runtime._server is not None:
        runtime._runtime._server.stop()
    sys.modules.pop("patera.mobile.screen", None)


def test_the_screen_opens_the_page_when_the_application_has_started(screen):
    app = screen.show()
    assert type(app.main_window).__name__ == "Window"
    assert app.main_window.content == "box"
    screen.run(app)
    assert app.main_window.content is app.web_view
    assert _View().open(app.web_view.url)[2] == "phone home"


def test_a_title_adds_a_bar(screen):
    screen.phone.monkeypatch.setenv("PATERA_MOBILE__TITLE", "Notes")
    app = screen.show()
    assert type(app.main_window).__name__ == "MainWindow"
    assert app.main_window.title == "Notes"
    screen.run(app)


def test_a_recreated_screen_uses_the_running_application(screen):
    old = screen.show()
    screen.run(old)
    origin = old.runtime.origin
    old.web_view.url = origin + "/notes"
    old._loaded(old.web_view)

    new = screen.show()
    assert new is not old and new.runtime is old.runtime
    screen.run(new)
    assert _View().open(new.web_view.url)[2] == "notes"
    assert screen.phone.module.CALLS == ["startup"]
    # The old screen's late events change nothing.
    before = new.web_view.url
    old.web_view.url = origin + "/home"
    old._loaded(old.web_view)
    old._hide(None)
    assert new.runtime.hidden is False and new.runtime._page == "/notes"
    assert new.web_view.url == before


def test_a_screen_replaced_during_the_start_opens_no_page(screen):
    old, new = screen.show(), None
    new = screen.show()
    screen.run(old)
    assert old.web_view is None
    screen.run(new)
    assert new.web_view is not None and screen.phone.module.CALLS == ["startup"]


def test_a_web_view_that_lost_its_cookie_is_let_in_again(screen):
    app = screen.show()
    screen.run(app)
    app.web_view.url = app.runtime.origin + "/notes"
    app._loaded(app.web_view)
    assert app.web_view.url == app.runtime.origin + "/notes"
    app.web_view.refused = True
    app._loaded(app.web_view)
    assert START_PATH in app.web_view.url
    assert _View().open(app.web_view.url)[2] == "notes"


def test_a_failed_start_shows_a_message_without_details(screen, capsys):
    app = screen.show(screen.phone.module.Broken)
    screen.run(app)
    page = app.main_window.content.html
    assert "could not start" in page and "Traceback" not in page
    assert "stopped while starting" in capsys.readouterr().err


def test_going_away_and_coming_back(screen):
    screen.phone.monkeypatch.setattr(sys, "platform", "ios")
    app = screen.show()
    app._show(None)  # iOS reports it at the start, before anything runs
    screen.run(app)
    origin = app.runtime.origin
    app.web_view.url = origin + "/notes#edited"  # changed by the page's script
    app._hide(None)
    assert app.runtime._page == "/notes#edited"
    assert not app.runtime._server.answers()
    app._show(None)
    assert app.runtime._server.answers()
    assert app.web_view.url == origin + "/notes#edited"  # not loaded again


def test_the_phone_opens_other_sites_and_keeps_the_cookies(screen, caplog):
    app = screen.show()
    calls: list[Any] = []
    app.platform = types.SimpleNamespace(
        set_up=lambda app, view: calls.append("set up"),
        open_outside=lambda app, url: calls.append(url),
        save_cookies=lambda: calls.append("saved"),
        shown=lambda app: calls.append("shown"),
    )
    screen.run(app)
    assert calls == ["set up"]
    assert app.may_open(app.runtime.origin + "/notes")
    assert not app.may_open("https://example.com/a")
    assert not app.may_open("myapp://x")
    assert calls == ["set up", "https://example.com/a"]
    assert "myapp://x" in caplog.text

    app.web_view.url = app.runtime.origin + "/notes"
    app._loaded(app.web_view)
    app._hide(None)
    app._show(None)
    assert calls[2:] == ["saved", "saved", "shown"]
    app.reopen()  # as after the web view's process ended
    assert _View().open(app.web_view.url)[2] == "notes"


def test_the_command_line_does_not_need_toga():
    import subprocess

    code = "import patera.mobile, sys, json; print(json.dumps(sorted(sys.modules)))"
    result = subprocess.run(
        [sys.executable, "-c", code], capture_output=True, text=True, timeout=60
    )
    assert result.returncode == 0, result.stderr
    loaded = {name.partition(".")[0] for name in json.loads(result.stdout)}
    assert not loaded & {"toga", "briefcase", "uvicorn", "psutil"}
