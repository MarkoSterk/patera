"""What the web view needs on Android beyond Toga."""

from __future__ import annotations

from typing import Any

from android.content import Intent
from android.graphics import Color
from android.net import Uri
from android.webkit import CookieManager, WebView
from androidx.core.graphics import Insets
from androidx.core.view import (
    OnApplyWindowInsetsListener,
    ViewCompat,
    WindowCompat,
    WindowInsetsCompat,
)
from java import dynamic_proxy, jarray, jint

from ._android_dialogs import PhoneChromeClient
from .runtime import covered_height, is_light


def set_up(app: Any, web_view: Any) -> None:
    configs = app.runtime.configs
    native = web_view._impl.native
    native.setBackgroundColor(Color.parseColor(configs.BACKGROUND_COLOR))
    native.setWebChromeClient(PhoneChromeClient(app))
    WebView.setWebContentsDebuggingEnabled(app.runtime.dev_tools)
    CookieManager.getInstance().setAcceptCookie(True)
    web_view.on_navigation_starting = lambda widget, url, **kwargs: app.may_open(url)

    # The page's color is behind the status bar too (see project.py), and
    # beside a camera cutout.
    window = app._impl.native.getWindow()
    window.getDecorView().setBackgroundColor(Color.parseColor(configs.BACKGROUND_COLOR))
    _keep_above_keyboard(window.getDecorView(), app.main_window._impl.container)
    bars = WindowCompat.getInsetsController(window, window.getDecorView())
    bars.setAppearanceLightStatusBars(is_light(configs.BACKGROUND_COLOR))

    app._impl.android_handleOnBackPressed = lambda: _back(app, native)
    app._impl.back_callback.setEnabled(True)


class _Insets(dynamic_proxy(OnApplyWindowInsetsListener)):  # type: ignore[misc]
    def __init__(self, changed: Any) -> None:
        super().__init__()
        self.changed = changed

    def onApplyWindowInsets(self, view: Any, insets: Any) -> Any:
        self.changed()
        # Newer web views make room for the keyboard themselves, on top of the
        # room made here: they must not hear of it.
        keyboard = WindowInsetsCompat.Type.ime()
        return (
            WindowInsetsCompat.Builder(insets).setInsets(keyboard, Insets.NONE).build()
        )


def _keep_above_keyboard(decor: Any, container: Any) -> None:
    """
    Since Android 16, apps are drawn behind the keyboard, which then covers
    the field the user types in. Toga gives its content the size of the view
    it is in; here, the part above the keyboard.
    """
    view = container.native_parent
    resize = container.resize_content

    def resize_content(width: int, height: int) -> None:
        insets = ViewCompat.getRootWindowInsets(decor)
        if insets is not None:
            keyboard = insets.getInsets(WindowInsetsCompat.Type.ime()).bottom
            position = jarray(jint)(2)
            view.getLocationInWindow(position)
            height -= covered_height(decor.getHeight(), position[1] + height, keyboard)
        resize(width, height)

    # Toga calls it after every layout; the keyboard alone causes none.
    container.resize_content = resize_content
    ViewCompat.setOnApplyWindowInsetsListener(
        container.native_content,
        _Insets(lambda: resize_content(view.getWidth(), view.getHeight())),
    )


def _back(app: Any, native: Any) -> None:
    """Back goes back in the page's history, and then leaves the app."""
    history = native.copyBackForwardList()
    index = history.getCurrentIndex()
    if index > 0 and app.runtime.is_own(history.getItemAtIndex(index - 1).getUrl()):
        native.goBack()
    else:
        # What Android itself does with the first screen of an app.
        app._impl.native.moveTaskToBack(True)


def open_outside(app: Any, url: str) -> None:
    """Opens ``url`` in the phone's browser, mail or phone app."""
    try:
        app._impl.native.startActivity(Intent(Intent.ACTION_VIEW, Uri.parse(url)))
    except Exception as error:  # nothing on the phone opens such addresses
        print(f"{url} cannot be opened: {error}")


def save_cookies() -> None:
    """
    The web view writes its cookies to disk only now and then. Someone who
    signs in and soon closes the app would have to sign in again.
    """
    CookieManager.getInstance().flush()


def shown(app: Any) -> None:
    pass
