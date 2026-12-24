"""
The application on the phone, apart from the screen: one server for the
life of the process, the page the user is on, and what the server must do
when the app goes to the background and comes back.

No Toga here. The screen (screen.py) calls everything but ``start()`` on
the main thread.
"""

from __future__ import annotations

import sys
import threading
from concurrent.futures import Future
from pathlib import Path
from typing import TYPE_CHECKING, Any, Optional
from urllib.parse import urlsplit

from patera.embedded import HOST, BackgroundServer, Program, prepare_program
from patera.embedded.folders import PORT_FILE_NAME, free_port

from .access import START_PATH, AccessGuard
from .mobile import MobileConfig, mobile_configs

if TYPE_CHECKING:
    from patera import Patera

#: File in the app's data folder with the page the user was on.
PAGE_FILE_NAME = "page"


class PhoneRuntime:
    """Runs one application for as long as the process lives."""

    def __init__(self, app_class: "type[Patera[Any]]", env_file: Path) -> None:
        self._app_class = app_class
        self._env_file = env_file
        self._started: Optional[Future[None]] = None
        self._hidden = False
        self._page: Optional[str] = None  # None: the index page
        self._saved_page: Optional[str] = None  # what the page file holds
        self._program: Optional[Program] = None
        # Set by _start():
        self._server: Optional[BackgroundServer] = None
        self._guard: Optional[AccessGuard] = None
        self.application: Any = None
        self.configs = MobileConfig.model_validate({})

    # ---- starting -------------------------------------------------------------------

    def start(self) -> "Future[None]":
        """
        Starts the application on a thread of its own, once: a screen that
        Android recreates gets the same future. Its result is an error when
        the application could not start. ``configs`` can be used at once.
        """
        if self._started is None:
            started: Future[None] = Future()
            self._started = started
            try:
                self._prepare()
            except Exception as error:
                started.set_exception(error)
                return started

            def run() -> None:
                try:
                    self._start()
                except BaseException as error:
                    started.set_exception(error)
                else:
                    started.set_result(None)

            threading.Thread(target=run, name="patera-mobile-start").start()
        return self._started

    def _prepare(self) -> None:
        """Loads the settings: the screen is made before the application exists."""
        self._program = prepare_program(
            self._app_class, self._env_file, log_to_data_folder=True
        )
        config_class = self._app_class._app_configs["configs"]  # type: ignore[attr-defined]
        try:
            configs = config_class()
        except ValueError:
            return  # creating the application reports what is wrong
        for name in config_class.model_fields:
            value = getattr(configs, name, None)
            if isinstance(value, MobileConfig):
                self.configs = value

    def _start(self) -> None:
        assert self._program is not None
        application = self._app_class()
        self.application = application
        self.configs = mobile_configs(application)
        if self.configs.RESTORE_PAGE:
            self._page = self._take_saved_page()
        self._guard = AccessGuard(application, self._index_path())
        server = BackgroundServer(
            self._guard, self._program.port, thread_name="patera-mobile-server"
        )
        server.start()
        self._server = server

    def _index_path(self) -> str:
        page = self.configs.INDEX_PAGE
        return f"{self.application.url_prefix}/{page.lstrip('/')}"

    @property
    def dev_tools(self) -> bool:
        setting = self.configs.DEV_TOOLS
        return bool(self.application.configs.DEBUG) if setting is None else setting

    # ---- addresses ------------------------------------------------------------------

    @property
    def origin(self) -> str:
        assert self._server is not None
        return f"http://{HOST}:{self._server.port}"

    def start_url(self) -> str:
        """An address that lets a new web view in, once, on the user's page."""
        assert self._guard is not None
        return self.origin + self._guard.start_path(self._page)

    def is_own(self, url: str) -> bool:
        """Whether ``url`` is an address of the application."""
        try:
            parts = urlsplit(url)
            port = parts.port
        except ValueError:
            return False
        own = urlsplit(self.origin)
        return (parts.scheme, parts.hostname, port) == (
            own.scheme,
            own.hostname,
            own.port,
        )

    def place_of(self, url: str) -> str:
        """
        Where a page of the application may lead: "here" in the web view,
        "outside" in the phone's browser, mail or phone app, or "nowhere".
        Nothing else is opened, since addresses of other kinds can make other
        apps do things.
        """
        scheme = url.split(":", 1)[0].lower()
        if self.is_own(url) or scheme in ("about", "blob"):
            return "here"
        if scheme in ("http", "https", "mailto", "tel"):
            return "outside"
        return "nowhere"

    # ---- the page the user is on ----------------------------------------------------

    def remember(self, url: Optional[str]) -> None:
        """Keeps the page of the web view's address ``url`` for the next start."""
        page = self.page_of(url)
        if page is None:
            return
        self._page = page
        if self.configs.RESTORE_PAGE and page != self._saved_page:
            try:
                self._page_file().write_text(page, encoding="utf-8")
                self._saved_page = page
            except OSError:
                pass  # an app that cannot remember the page is no reason to fail

    def page_of(self, url: Optional[str]) -> Optional[str]:
        """``url`` without the origin, or None when it is no page of the application."""
        if not url or self._server is None or not self.is_own(url):
            return None
        parts = urlsplit(url)
        if parts.path == START_PATH:
            return None
        page = parts._replace(scheme="", netloc="").geturl()
        return page if _is_path(page) else None

    def _page_file(self) -> Path:
        assert self._program is not None
        return self._program.data_folder / PAGE_FILE_NAME

    def _take_saved_page(self) -> Optional[str]:
        """
        The saved page. The file is removed until the page has loaded again,
        so a page that brings the app down does not do so at every start.
        """
        path = self._page_file()
        try:
            page = path.read_text(encoding="utf-8")
            path.unlink()
        except (OSError, ValueError):
            return None
        return page if _is_path(page) else None

    # ---- background and foreground --------------------------------------------------

    @property
    def hidden(self) -> bool:
        return self._hidden

    def hide(self) -> None:
        """
        The app went to the background. iOS suspends it within seconds and
        may take its listening socket away, so the port is closed; Android
        leaves the socket alone.
        """
        self._hidden = True
        if sys.platform == "ios" and self._server is not None:
            self._server.pause()

    def show(self) -> bool:
        """
        The app came to the foreground: the server accepts connections when
        this returns. False when the port had to change, because another app
        took it meanwhile; the web view must then open ``start_url()``.
        """
        self._hidden = False
        return self._listen()

    def after_start(self) -> None:
        """
        The application has started, on the main thread again. The app may
        have gone to the background, and even been suspended, meanwhile.
        """
        if self._hidden:
            self.hide()
        else:
            self._listen()

    def _listen(self) -> bool:
        server = self._server
        if server is None:  # still starting
            return True
        try:
            server.resume()
            if not server.answers():
                server.reopen()
            return True
        except OSError:
            assert self._program is not None
            server.port = free_port()
            server.resume()
            try:
                port_file = self._program.data_folder / PORT_FILE_NAME
                port_file.write_text(str(server.port), encoding="utf-8")
            except OSError:
                pass
            return False


def is_light(color: str) -> bool:
    """Whether dark text is readable on ``color`` ("#RRGGBB")."""
    red, green, blue = (int(color[i : i + 2], 16) for i in (1, 3, 5))
    return 0.299 * red + 0.587 * green + 0.114 * blue > 140


def covered_height(window: int, bottom: int, keyboard: int) -> int:
    """
    How much of a view the keyboard covers: ``bottom`` is where the view ends
    in a window of the height ``window``. Nothing where the system made the
    window's content smaller itself.
    """
    return max(0, keyboard - max(0, window - bottom))


def _is_path(page: str) -> bool:
    """Whether ``page`` stays within the application ("//host" would not)."""
    return page.startswith("/") and page[1:2] not in ("/", "\\") and "\n" not in page


#: The runtime of this process. Android runs the app's main module again when
#: it recreates the screen, but imported modules stay.
_runtime: Optional[PhoneRuntime] = None


def runtime_for(app_class: "type[Patera[Any]]", env_file: Path) -> PhoneRuntime:
    global _runtime
    if _runtime is None:
        _runtime = PhoneRuntime(app_class, env_file)
    return _runtime
