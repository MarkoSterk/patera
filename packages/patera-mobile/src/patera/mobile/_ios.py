"""What the web view needs on iOS beyond Toga."""

# No "from __future__ import annotations": rubicon-objc reads the annotations
# of the @objc_method methods, so what they take and return stays plain there.

from typing import Any, Callable, Optional

from rubicon.objc import (
    Block,
    NSInteger,
    NSObject,
    ObjCBlock,
    ObjCClass,
    ObjCInstance,
    at,
    objc_id,
    objc_method,
    objc_property,
)
from toga_iOS.libs import (
    UIAlertAction,
    UIAlertActionStyle,
    UIAlertController,
    UIAlertControllerStyle,
    WKUIDelegate,
)

from .runtime import is_light

NSBundle = ObjCClass("NSBundle")
NSURL = ObjCClass("NSURL")
UIApplication = ObjCClass("UIApplication")
UIColor = ObjCClass("UIColor")
UIScreen = ObjCClass("UIScreen")

#: UIUserInterfaceStyle
LIGHT, DARK = 1, 2
#: WKNavigationActionPolicy
CANCEL, ALLOW = 0, 1


class PhoneWebDelegate(NSObject, protocols=[WKUIDelegate]):  # type: ignore[call-arg, misc]
    """
    Answers the web view instead of Toga: which pages it opens itself, what
    happens when the system ends its process, and the page's dialogs.
    """

    app = objc_property(object, weak=True)

    # ---- pages ----------------------------------------------------------------------

    @objc_method
    def webView_decidePolicyForNavigationAction_decisionHandler_(
        self, webView, navigationAction, decisionHandler
    ) -> None:
        frame = navigationAction.targetFrame
        # No frame: a new window. Frames within a page may show other sites.
        inner = frame is not None and not frame.isMainFrame()
        allowed = inner or self.app.may_open(str(navigationAction.request.URL))
        ObjCBlock(decisionHandler, None, NSInteger)(ALLOW if allowed else CANCEL)

    @objc_method
    def webView_createWebViewWithConfiguration_forNavigationAction_windowFeatures_(
        self,
        webView,
        configuration,
        navigationAction,
        windowFeatures,
    ) -> objc_id:
        # An app has one window: the page opens in it.
        webView.loadRequest(navigationAction.request)
        return None

    @objc_method
    def webView_didFinishNavigation_(self, webView, navigation) -> None:
        webView.webView_didFinishNavigation_(webView, navigation)  # Toga's

    @objc_method
    def webViewWebContentProcessDidTerminate_(self, webView) -> None:
        # The system took the page's memory. Without this the page stays blank.
        self.app.reopen()

    # ---- dialogs --------------------------------------------------------------------

    @objc_method
    def webView_runJavaScriptAlertPanelWithMessage_initiatedByFrame_completionHandler_(
        self, webView, message, frame, completionHandler
    ) -> None:
        _ask(self.app, message, lambda text: ObjCBlock(completionHandler, None)(), None)

    @objc_method
    def webView_runJavaScriptConfirmPanelWithMessage_initiatedByFrame_completionHandler_(
        self, webView, message, frame, completionHandler
    ) -> None:
        def answer(value):
            ObjCBlock(completionHandler, None, bool)(value)

        _ask(self.app, message, lambda text: answer(True), lambda: answer(False))

    @objc_method
    def webView_runJavaScriptTextInputPanelWithPrompt_defaultText_initiatedByFrame_completionHandler_(
        self,
        webView,
        prompt,
        defaultText,
        frame,
        completionHandler,
    ) -> None:
        def answer(value):
            ObjCBlock(completionHandler, None, objc_id)(value)

        _ask(
            self.app,
            prompt,
            lambda text: answer(at(text)),
            lambda: answer(None),
            field="" if defaultText is None else str(defaultText),
        )


def _word(word: str) -> str:
    """A word of the system's own buttons, in the user's language."""
    bundle = NSBundle.bundleForClass(UIApplication)
    return str(bundle.localizedStringForKey(word, value=word, table=None))


def _ask(
    app: Any,
    message: Any,
    accept: Callable[[str], None],
    refuse: Optional[Callable[[], None]],
    field: Optional[str] = None,
) -> None:
    dialog = UIAlertController.alertControllerWithTitle(
        app.formal_name, message=message, preferredStyle=UIAlertControllerStyle.Alert
    )
    if field is not None:

        def prepare(text_field: objc_id) -> None:
            ObjCInstance(text_field).text = field

        dialog.addTextFieldWithConfigurationHandler(Block(prepare, None, objc_id))

    def accepted(action: objc_id) -> None:
        accept("" if field is None else str(dialog.textFields.objectAtIndex(0).text))

    def refused(action: objc_id) -> None:
        if refuse is not None:
            refuse()

    if refuse is not None:
        dialog.addAction(
            UIAlertAction.actionWithTitle(
                _word("Cancel"),
                style=UIAlertActionStyle.Cancel,
                handler=Block(refused, None, objc_id),
            )
        )
    dialog.addAction(
        UIAlertAction.actionWithTitle(
            _word("OK"),
            style=UIAlertActionStyle.Default,
            handler=Block(accepted, None, objc_id),
        )
    )
    controller = app.main_window._impl.native.rootViewController
    while controller.presentedViewController is not None:
        controller = controller.presentedViewController
    controller.presentViewController(dialog, animated=True, completion=None)


def set_up(app: Any, web_view: Any) -> None:
    configs = app.runtime.configs
    native = web_view._impl.native
    # The web view does not keep its delegate alive.
    app.web_delegate = PhoneWebDelegate.alloc().init()
    app.web_delegate.app = app
    native.navigationDelegate = app.web_delegate
    native.UIDelegate = app.web_delegate
    native.allowsBackForwardNavigationGestures = True

    color = configs.BACKGROUND_COLOR
    red, green, blue = (int(color[i : i + 2], 16) / 255 for i in (1, 3, 5))
    background = UIColor.colorWithRed(red, green=green, blue=blue, alpha=1.0)
    native.opaque = False
    native.backgroundColor = background
    # Behind the status bar and the home indicator:
    app.main_window._impl.native.rootViewController.view.backgroundColor = background
    # Toga makes every web view inspectable.
    native.inspectable = app.runtime.dev_tools
    shown(app)


def shown(app: Any) -> None:
    """
    The status bar's text must be readable on the page's color, whether the
    phone is in dark mode or not; the page itself still follows the phone.
    """
    if app.web_view is None:
        return
    light = is_light(app.runtime.configs.BACKGROUND_COLOR)
    window = app.main_window._impl.native
    window.rootViewController.overrideUserInterfaceStyle = LIGHT if light else DARK
    phone = UIScreen.mainScreen.traitCollection.userInterfaceStyle
    app.web_view._impl.native.overrideUserInterfaceStyle = phone


def open_outside(app: Any, url: str) -> None:
    """Opens ``url`` in the phone's browser, mail or phone app."""
    address = NSURL.URLWithString(url)
    if address is not None:
        UIApplication.sharedApplication.openURL(
            address, options={}, completionHandler=None
        )


def save_cookies() -> None:
    """iOS saves them itself."""
