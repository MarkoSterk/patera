"""
Android and iOS apps from Patera applications.

Register the extension:

    class App(Patera):
        app_extensions = [Mobile]

The app runs the application on the phone itself: ``run_on_phone(App)``
serves it on 127.0.0.1, on a background thread, and shows it in a web view
that fills the screen. Nothing else on the phone can use that address (see
access.py).
"""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, Any, Generic, Optional, TypeVar
from urllib.parse import urlsplit

from pydantic import BaseModel, Field, field_validator

from patera.base_extension import BaseExtension
from patera.cli import CLIController, cli_controller, command

if TYPE_CHECKING:
    from patera import Patera

AppT = TypeVar("AppT", bound="Patera[Any]", default="Patera[Any]")


class MobileConfig(BaseModel):
    """Settings of the Mobile extension (``MOBILE``)."""

    INDEX_PAGE: str = Field(
        "/",
        description=(
            "Page the app opens: a path of the application, relative to "
            "URL_PREFIX ('/', '/dashboard')."
        ),
    )
    TITLE: Optional[str] = Field(
        None,
        description=(
            "Title of a bar above the page. Not set: no bar, the page fills the screen."
        ),
    )
    BACKGROUND_COLOR: str = Field(
        "#FFFFFF",
        pattern=r"^#[0-9A-Fa-f]{6}$",
        description=(
            "Color shown before the page has loaded; set it to the page's "
            "background to avoid a flash, for example in a dark design."
        ),
    )
    RESTORE_PAGE: bool = Field(
        True,
        description=(
            "Open the page the user was on when the app starts again: phones "
            "end apps in the background at any time. INDEX_PAGE opens when "
            "there is none or it fails."
        ),
    )
    DEV_TOOLS: Optional[bool] = Field(
        None,
        description=(
            "The page can be inspected from a computer (chrome://inspect, "
            "Safari's Develop menu). Not set: on when DEBUG is on."
        ),
    )

    @field_validator("INDEX_PAGE")
    @classmethod
    def _path_of_the_application(cls, value: str) -> str:
        parts = urlsplit(value)
        if parts.scheme or parts.netloc:
            raise ValueError("INDEX_PAGE must be a path of the application.")
        return value


class Mobile(BaseExtension[AppT, MobileConfig], Generic[AppT]):
    """
    The settings of the application as an Android or iOS app, and the
    ``mobile:`` commands that make one. What the commands need is imported
    when they run: the phone does not have it.
    """

    def init(self) -> None:
        self.app.register_cli_controller(MobileCLIController(self.app, self))

    def write_env(self, path: str = "mobile.env") -> Path:
        """Writes the app's settings file, mobile.env, to edit."""
        from .envfile import write_env_file

        return write_env_file(self.app, Path(path))

    def write_config(self, path: str = "mobile.toml") -> Path:
        """Writes the file that describes the app, mobile.toml, to edit."""
        from .project_file import write_config_file

        return write_config_file(self.app, Path(path))

    def run(self, system: str, device: str = "") -> None:
        """Builds the app and runs it on a phone, an emulator or a simulator."""
        from .project import AppProject

        AppProject(self.app, system).run(device)

    def package(self, system: str, kind: str = "") -> Path:
        """Builds the app for release, unsigned; returns what to sign."""
        from .project import AppProject

        return AppProject(self.app, system).package_app(kind)


@cli_controller(name="mobile")
class MobileCLIController(CLIController[Any]):
    def __init__(self, app: Any, mobile: Mobile[Any]) -> None:
        super().__init__(app)
        self._mobile = mobile

    @command(
        "check",
        help="Check that this computer and the project are ready (system: android or ios; default: both)",
    )
    async def check(self, system: str = "") -> None:
        from .check import check

        results = check(self.app, system)
        for result in results:
            print(result)
        missing = sum(not result.ok for result in results)
        if missing:
            raise RuntimeError(f"{missing} of {len(results)} checks failed.")

    @command("env", help="Write the app's settings file to edit (default: mobile.env)")
    async def env(self, path: str = "mobile.env") -> None:
        env_file = self._mobile.write_env(path)
        print(
            f"Wrote {env_file}. Set the app's settings in it (no secrets); "
            "mobile:run and mobile:package put it into the app."
        )

    @command(
        "config",
        help="Write the file that describes the app to edit (default: mobile.toml)",
    )
    async def config(self, path: str = "mobile.toml") -> None:
        config_file = self._mobile.write_config(path)
        print(f"Wrote {config_file}. Set the app's identifier in it.")

    @command(
        "run",
        help="Build the app and run it on a phone, emulator or simulator (system: android or ios)",
    )
    async def run(self, system: str, device: str = "") -> None:
        self._mobile.run(system, device)

    @command(
        "package",
        help=(
            "Build the app for release, unsigned (system: android or ios; "
            "kind for android: aab, apk or debug-apk)"
        ),
    )
    async def package(self, system: str, kind: str = "") -> None:
        result = self._mobile.package(system, kind)
        if system.lower() == "ios":
            print(
                f"The app builds for iPhones. To sign and upload it, open {result} in "
                "Xcode, choose your team under Signing & Capabilities, then "
                "Product > Archive."
            )
        elif kind == "debug-apk":
            print(f"Packaged app: {result} (signed for testing only)")
        else:
            print(f"Packaged app: {result}. It is not signed yet.")


def mobile_configs(app: Any) -> MobileConfig:
    """The application's MOBILE settings, or the defaults without the extension."""
    for extension in app.extensions.values():
        if isinstance(extension, Mobile):
            return extension.configs
    return MobileConfig.model_validate({})


def run_on_phone(
    app_class: "type[Patera[Any]]", env_file: Optional[Path] = None
) -> None:
    """
    Runs the application on the phone and shows it in a web view: the entry
    point of an Android or iOS app.

    Before the application is created, its settings are loaded under the
    environment variables already set: the installation's settings.env in
    the app's data folder, then ``env_file``, by default the ``mobile.env``
    next to the main module. A configuration that declares SECRET_KEY gets
    a key of its own at the first start, kept in settings.env. The log files
    go to the data folder too, and the application runs in production mode
    unless PATERA_DEBUG says otherwise.

    Android calls this again in the same process when it recreates the
    screen, for example after a change of the system's language; the
    application then keeps running and only the web view is new.
    """
    from .screen import show

    show(app_class, env_file)
