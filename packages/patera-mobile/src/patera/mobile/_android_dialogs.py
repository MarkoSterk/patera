"""
What a web page may ask of the phone on Android: alert(), confirm(),
prompt() and choosing files. Without it, the web view answers for the user.

A static proxy: the app's build makes a Java class of it, so the module
must be listed in the build (_STATIC_PROXIES in project.py).
"""

from __future__ import annotations

from typing import Any, Callable, Optional

from android import R
from android.app import Activity, AlertDialog
from android.content import DialogInterface, Intent
from android.net import Uri
from android.webkit import (
    JsPromptResult,
    JsResult,
    ValueCallback,
    WebChromeClient,
    WebView,
)
from android.widget import EditText, FrameLayout
from java import Override, dynamic_proxy, jarray, jboolean, static_proxy
from java.lang import String


class _Click(dynamic_proxy(DialogInterface.OnClickListener)):  # type: ignore[misc]
    def __init__(self, answer: Callable[[], None]) -> None:
        super().__init__()
        self.answer = answer

    def onClick(self, dialog: Any, which: int) -> None:
        self.answer()


class _Cancel(dynamic_proxy(DialogInterface.OnCancelListener)):  # type: ignore[misc]
    def __init__(self, answer: Callable[[], None]) -> None:
        super().__init__()
        self.answer = answer

    def onCancel(self, dialog: Any) -> None:
        self.answer()


class PhoneChromeClient(static_proxy(WebChromeClient)):  # type: ignore[misc]
    def __init__(self, app: Any) -> None:
        super().__init__()
        self.app = app

    def _ask(
        self,
        message: str,
        accept: Callable[[], None],
        refuse: Optional[Callable[[], None]],
        view: Any = None,
    ) -> bool:
        dialog = AlertDialog.Builder(self.app._impl.native)
        dialog.setTitle(self.app.formal_name)
        dialog.setMessage(message)
        if view is not None:
            dialog.setView(view)
        dialog.setPositiveButton(R.string.ok, _Click(accept))
        if refuse is not None:
            dialog.setNegativeButton(R.string.cancel, _Click(refuse))
        # Back, or a tap beside the dialog. The page waits for an answer.
        dialog.setOnCancelListener(_Cancel(refuse or accept))
        dialog.show()
        return True

    @Override(jboolean, [WebView, String, String, JsResult])
    def onJsAlert(self, view: Any, url: Any, message: Any, result: Any) -> bool:
        return self._ask(str(message), result.confirm, None)

    @Override(jboolean, [WebView, String, String, JsResult])
    def onJsConfirm(self, view: Any, url: Any, message: Any, result: Any) -> bool:
        return self._ask(str(message), result.confirm, result.cancel)

    @Override(jboolean, [WebView, String, String, String, JsPromptResult])
    def onJsPrompt(
        self, view: Any, url: Any, message: Any, default: Any, result: Any
    ) -> bool:
        activity = self.app._impl.native
        field = EditText(activity)
        field.setText("" if default is None else str(default))
        field.setSingleLine(True)
        margin = int(20 * activity.getResources().getDisplayMetrics().density)
        frame = FrameLayout(activity)
        frame.setPadding(margin, 0, margin, 0)
        frame.addView(field)
        return self._ask(
            str(message),
            lambda: result.confirm(field.getText().toString()),
            result.cancel,
            frame,
        )

    @Override(jboolean, [WebView, ValueCallback, WebChromeClient.FileChooserParams])
    def onShowFileChooser(self, view: Any, callback: Any, params: Any) -> bool:
        intent = params.createIntent()
        if params.getMode() == WebChromeClient.FileChooserParams.MODE_OPEN_MULTIPLE:
            intent.putExtra(Intent.EXTRA_ALLOW_MULTIPLE, True)

        def chosen(code: int, data: Any) -> None:
            files: list[Any] = []
            if code == Activity.RESULT_OK and data is not None:
                several = data.getClipData()
                if several is not None:
                    files = [
                        several.getItemAt(index).getUri()
                        for index in range(several.getItemCount())
                    ]
                elif data.getData() is not None:
                    files = [data.getData()]
            # None: nothing was chosen, and the page may ask again.
            callback.onReceiveValue(jarray(Uri)(files) if files else None)

        try:
            self.app._impl.start_activity(intent, on_complete=chosen)
        except Exception as error:  # no app on the phone can open files
            print(f"Files cannot be chosen: {error}")
            callback.onReceiveValue(None)
        return True
