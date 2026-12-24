"""
The screen of the app: a Toga app with nothing but a web view.

Toga is installed by the app's build, only on phones (see project.py), so
this module is imported when the app runs, not by the command line.
"""

from __future__ import annotations

import html
import importlib
import logging
import sys
import traceback
from concurrent.futures import Future
from pathlib import Path
from typing import TYPE_CHECKING, Any, Optional

import toga

from .access import REFUSED_MARK
from .runtime import PhoneRuntime, runtime_for

if TYPE_CHECKING:
    from patera import Patera

logger = logging.getLogger(__name__)

_REFUSED = f"document.getElementById({REFUSED_MARK!r}) !== null"


def _platform() -> Any:
    """What this phone's web view needs beyond Toga."""
    name = {"android": "_android", "ios": "_ios"}.get(sys.platform)
    if name is None:
        return None  # "briefcase dev", in a window on the computer
    return importlib.import_module(f".{name}", __package__)


class PhoneApp(toga.App):
    """
    One screen. Android makes a new one, in the same process, whenever it
    recreates the activity; the runtime then already has the application.
    """

    #: The newest screen: the web views of the ones before it are gone.
    current: Optional["PhoneApp"] = None

    def __init__(self, runtime: PhoneRuntime) -> None:
        self.runtime = runtime
        self.platform = _platform()
        self.web_view: Any = None
        super().__init__()

    def startup(self) -> None:
        PhoneApp.current = self
        started = self.runtime.start()
        configs = self.runtime.configs
        events: dict[str, Any] = {"on_hide": self._hide, "on_show": self._show}
        if configs.TITLE:
            self.main_window = toga.MainWindow(title=configs.TITLE, **events)
        else:  # no bar above the page
            self.main_window = toga.Window(**events)
        self.main_window.content = toga.Box(
            style=toga.style.Pack(background_color=configs.BACKGROUND_COLOR)
        )
        self.main_window.show()
        # Not a coroutine: the event loop of a screen that Android replaced
        # cannot await anything any more.
        started.add_done_callback(
            lambda future: self.loop.call_soon_threadsafe(self._started, future)
        )

    def _started(self, started: "Future[None]") -> None:
        if PhoneApp.current is not self:
            return
        error = started.exception()
        if error is not None:
            self._show_error(error)
            return
        try:
            self.runtime.after_start()
            self._open_web_view()
        except Exception as problem:
            self._show_error(problem)

    def _open_web_view(self) -> None:
        self.web_view = toga.WebView(
            on_webview_load=self._loaded, style=toga.style.Pack(flex=1)
        )
        if self.platform is not None:
            self.platform.set_up(self, self.web_view)
        self.main_window.content = self.web_view
        self.web_view.url = self.runtime.start_url()

    def _show_error(self, error: BaseException) -> None:
        logger.error("The application could not start", exc_info=error)
        traceback.print_exception(error, file=sys.stderr)
        view = toga.WebView(style=toga.style.Pack(flex=1))
        self.main_window.content = view
        details = ""
        application = self.runtime.application
        if application is not None and application.configs.DEBUG:
            details = (
                f"<pre>{html.escape(''.join(traceback.format_exception(error)))}</pre>"
            )
        view.set_content(
            "",
            '<!doctype html><meta name="viewport" content="width=device-width">'
            '<body style="font: 17px system-ui; margin: 24px">'
            f"<h1>The app could not start</h1><p>Close it and try again.</p>{details}",
        )

    def _loaded(self, widget: Any, **kwargs: Any) -> None:
        if PhoneApp.current is not self or self.web_view is None:
            return
        self.runtime.remember(self.web_view.url)
        self._save_cookies()
        # The web view lost its cookie, for example because the system
        # restarted its processes: let it in again.
        self.web_view.evaluate_javascript(_REFUSED).future.add_done_callback(
            self._let_in
        )

    def may_open(self, url: str) -> bool:
        """Whether the web view opens ``url`` itself; other sites open outside."""
        place = self.runtime.place_of(url)
        if place == "outside" and self.platform is not None:
            self.platform.open_outside(self, url)
        elif place == "nowhere":
            logger.warning("The app does not open addresses like %s", url[:80])
        return place == "here"

    def reopen(self) -> None:
        """Opens the user's page again."""
        if PhoneApp.current is self and self.web_view is not None:
            self.web_view.url = self.runtime.start_url()

    def _save_cookies(self) -> None:
        if self.platform is not None:
            self.platform.save_cookies()

    def _let_in(self, refused: Any) -> None:
        if refused.cancelled() or refused.exception() or refused.result() is not True:
            return
        self.reopen()

    def _hide(self, widget: Any, **kwargs: Any) -> None:
        if PhoneApp.current is not self:
            return
        if self.web_view is not None:
            # Pages that change their address without loading are seen here.
            self.runtime.remember(self.web_view.url)
            self._save_cookies()
        self.runtime.hide()

    def _show(self, widget: Any, **kwargs: Any) -> None:
        if PhoneApp.current is not self:
            return
        if self.platform is not None:
            self.platform.shown(self)
        if not self.runtime.show():
            self.reopen()


def show(app_class: "type[Patera[Any]]", env_file: Optional[Path]) -> None:
    if env_file is None:
        main = getattr(sys.modules.get("__main__"), "__file__", None)
        env_file = Path(main or ".").parent / "mobile.env"
    PhoneApp(runtime_for(app_class, env_file)).main_loop()
