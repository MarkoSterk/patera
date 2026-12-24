"""
Finds and registers the application's components (controllers, CLI
controllers, exception handlers, middleware and loggers) by scanning
the app's folders.

Part of the Patera application object; see ``patera.patera.Patera``.
"""

# mypy: check-untyped-defs = True
from __future__ import annotations

import importlib
import importlib.metadata
import inspect
import os
import sys
from dataclasses import dataclass, field
from pathlib import Path
from types import ModuleType
from typing import (
    List,
    Optional,
    Sequence,
    Type,
)


from ..utilities import (
    find_discoverable_modules,
    find_package_path,
    find_packaged_modules,
)
from ..controller import Controller
from ..exceptions import ExceptionHandler
from ..middleware import MiddlewareBase
from ..cli import CLIController
from ..logging.logger_config_base import LoggerBase
from ..open_api import OpenAPIController
from ..static import Static

from ._base import AppPart


@dataclass
class _ModuleFinding:
    """What discovery found in one imported module."""

    path: str
    registered: list[str] = field(default_factory=list)
    skipped: list[str] = field(default_factory=list)


@dataclass
class _KindReport:
    """What discovery found for one component kind."""

    label: str
    searched: list[str]
    folders: list[str]
    missing_configured: list[str]
    config_option: str
    modules: list[_ModuleFinding] = field(default_factory=list)


# Component kind -> (report label, marker attribute set by its decorator,
# decorator name used in the report)
_KINDS: dict[type, tuple[str, str, str]] = {
    Controller: ("Controllers", "_controller_path", "@path"),
    CLIController: ("CLI controllers", "_cli_controller", "@cli_controller"),
    ExceptionHandler: ("Exception handlers", "_exc_handler", "@exception_handler"),
    MiddlewareBase: ("Middleware", "_middleware", "@middleware"),
    LoggerBase: ("Loggers", "_logger", "@logger"),
}

_CONTROLLERS = "CONTROLLER_FOLDERS"


class ModuleLoader(AppPart):
    """
    Finds and registers the application's components (controllers, CLI
    controllers, exception handlers, middleware and loggers) by scanning
    the app's folders.

    Every public module (one whose file and folder names do not start with
    ``_``) below a discovery folder is imported; the decorator on a class
    decides whether it is registered. Modules are found by their ``.py``
    files. Only for a folder without any, the import system is asked, which
    also knows compiled modules and those inside an archive (Android apps).

    Method bodies work on the application (``app``) and call its methods,
    so a Patera subclass that overrides one of them is still honoured.
    """

    __slots__ = ("report", "_current_report")

    def __init__(self, app) -> None:
        super().__init__(app)
        self.report: list[_KindReport] = []
        self._current_report: Optional[_KindReport] = None

    def load_controllers_exc_handlers_middleware(self, cli_mode: bool = False) -> None:
        app = self._app
        self.report = []

        self._load_kind(
            ["logging", "loggers"],
            app._configs.LOGGER_FOLDERS,
            "LOGGER_FOLDERS",
            LoggerBase,
        )
        self._load_kind(
            ["cli", "cli_controllers", "clis"],
            app._configs.CLI_CONTROLLER_FOLDERS,
            "CLI_CONTROLLER_FOLDERS",
            CLIController,
        )

        if cli_mode:
            return

        self._load_kind(
            ["api", "public", "controllers", "routers", "routes"],
            app._configs.CONTROLLER_FOLDERS,
            _CONTROLLERS,
            Controller,
        )
        self._load_kind(
            ["exceptions", "exc_controllers"],
            app._configs.EXCEPTION_HANDLER_FOLDERS,
            "EXCEPTION_HANDLER_FOLDERS",
            ExceptionHandler,
        )
        self._load_kind(
            ["middleware", "middlewares"],
            app._configs.MIDDLEWARE_FOLDERS,
            "MIDDLEWARE_FOLDERS",
            MiddlewareBase,
        )

        if app._configs.DEBUG:
            app.logger.info(self.format_report())

    def _load_kind(
        self,
        default_folders: list[str],
        configured_folders: Optional[Sequence[str]],
        config_option: str,
        load_class: Type,
    ) -> None:
        app = self._app
        app_root = Path(app._root_path)
        configured = list(configured_folders or [])
        folders = app._unique_list([*default_folders, *configured])

        label = _KINDS.get(load_class, (load_class.__name__, "", ""))[0]
        if load_class is CLIController and not app._cli_mode:
            label += " (registered only by CLI commands)"
        existing = [
            f for f in folders if (app_root / f).is_dir() or self._package_path(f)
        ]
        self._current_report = _KindReport(
            label=label,
            searched=folders,
            folders=existing,
            missing_configured=[f for f in configured if f not in existing],
            config_option=config_option,
        )
        self.report.append(self._current_report)
        try:
            app._load_detected_modules_once(folders, load_class)
        finally:
            self._current_report = None

    def _package_path(self, folder: str) -> list[str]:
        """
        Where the import system finds the modules of ``folder``, relative to
        the application package; empty when it does not know the folder.
        """
        app_root = Path(self._app._root_path)
        package = sys.modules.get(app_root.name)
        package_file = getattr(package, "__file__", None)
        if not package_file or Path(os.path.abspath(package_file)).parent != app_root:
            return []  # a module of that name from elsewhere, or none
        if Path(folder).is_absolute():
            return []
        locations = list(getattr(package, "__path__", []))
        for part in Path(folder).parts:
            if "." in part:
                return []
            locations = find_package_path(part, locations)
        return locations

    def unique_list(self, values: list[str]) -> list[str]:
        """
        Returns a list with duplicates removed while preserving order.
        """
        return list(dict.fromkeys(values))

    def load_detected_modules_once(
        self,
        folders: list[str],
        load_class: Type,
    ) -> None:
        """
        Scans folders for public Python modules and loads each discovered file
        only once. This protects against duplicate default/configured folders
        and overlapping scans.
        """
        app = self._app
        app_root: Path = Path(app._root_path)
        loaded_files: set[Path] = set()
        unique_files: list[Path] = []

        for folder in app._unique_list(folders):
            root = app_root / folder
            files = find_discoverable_modules(root) or find_packaged_modules(
                root, self._package_path(folder)
            )
            for file in files:
                resolved_file = file.resolve()
                if resolved_file in loaded_files:
                    continue
                loaded_files.add(resolved_file)
                unique_files.append(file)

        app._load_detected_module(unique_files, load_class)

    def load_detected_module(self, file_paths: List[Path], load_class: Type) -> None:
        """
        Imports the given files and registers the implementations of
        ``load_class`` they contain:
            - controllers
            - CLI controllers
            - exception handlers
            - middleware
            - loggers

        A class is handled once, under the module that defines it when that
        module is among the files; a class imported from elsewhere is handled
        under the module that imports it.
        """
        app = self._app
        app_root = Path(app._root_path)
        root_package = app_root.name

        modules: list[tuple[Path, ModuleType]] = []
        for file_path in file_paths:
            relative_path = file_path.relative_to(app_root)
            module_path = relative_path.with_suffix("")
            import_path = f"{root_package}.{'.'.join(module_path.parts)}"
            modules.append((file_path, importlib.import_module(import_path)))

        scanned_modules = {module.__name__ for _, module in modules}
        handled: set[type] = set()
        report = self._current_report
        _, marker, decorator = _KINDS.get(load_class, ("", "", ""))

        for file_path, module in modules:
            finding = _ModuleFinding(path=file_path.relative_to(app_root).as_posix())
            if report is not None:
                report.modules.append(finding)

            for _, obj in inspect.getmembers(
                module,
                lambda _obj: inspect.isclass(_obj) and issubclass(_obj, load_class),
            ):
                if obj is load_class or obj in handled:
                    continue
                defined_here = obj.__module__ == module.__name__
                if not defined_here and obj.__module__ in scanned_modules:
                    continue  # handled under the module that defines it
                handled.add(obj)

                ignore: bool = getattr(obj, "_ignore", False)
                dev_only: bool = getattr(obj, "_development", False)

                if ignore:
                    finding.skipped.append(f"{obj.__name__} (@ignore)")
                    continue
                if dev_only and not app._configs.DEBUG:
                    finding.skipped.append(f"{obj.__name__} (@development)")
                    continue

                if self._register(obj):
                    finding.registered.append(obj.__name__)
                elif defined_here and marker:
                    finding.skipped.append(f"{obj.__name__} (no {decorator})")

    def _register(self, obj: type) -> bool:
        """Registers a discovered class; False when it is not decorated."""
        app = self._app

        if issubclass(obj, Controller):
            if getattr(obj, "_controller_path", None) is None:
                return False
            app.register_controller(obj)
            return True

        if issubclass(obj, CLIController):
            if not getattr(obj, "_cli_controller", False):
                return False
            app.register_cli_controller(obj(app))
            return True

        if issubclass(obj, MiddlewareBase):
            if not getattr(obj, "_middleware", False):
                return False
            app.register_middleware(obj)
            return True

        if issubclass(obj, ExceptionHandler):
            if not getattr(obj, "_exc_handler", False):
                return False
            app.register_exception_handler(obj)
            return True

        if issubclass(obj, LoggerBase):
            if not getattr(obj, "_logger", False):
                return False
            # A logger class imported into a second module must not
            # add a second sink.
            if obj in app._registered_loggers:
                return True
            app._registered_loggers.add(obj)
            app.logger.info(f"Registering logger sink: {obj.__name__}")
            logger_component = obj(app)
            app._loggers.append(logger_component)
            app._logger_sink_ids.append(logger_component.configure())
            return True

        return False

    def warn_without_controllers(self) -> None:
        """
        Logs a warning when the application serves nothing of its own: no
        controller was discovered, registered by hand or by an extension, and
        no static pages are served. Called once startup has finished, since
        startup methods may still register controllers.
        """
        app = self._app
        # Static files and the OpenAPI page are registered by default.
        default = (Static, OpenAPIController)
        if app._cli_mode or any(
            type(c) not in default for c in app._controllers.values()
        ):
            return

        kind = next((k for k in self.report if k.config_option == _CONTROLLERS), None)
        searched = ", ".join(kind.searched) if kind else "none"
        skipped = [s for m in kind.modules for s in m.skipped] if kind else []
        app.logger.warning(
            "No controllers are registered, so the application has no routes of its "
            f"own. Folders searched in {app._root_path}: {searched}"
            f"{' (skipped: ' + ', '.join(skipped) + ')' if skipped else ''}. "
            "Check that the controllers are in one of them or in a folder listed in "
            f"{_CONTROLLERS}, that their classes are decorated with @path, and, in a "
            "packaged application, that nested folders have an __init__.py. "
            "Controllers can also be registered with register_controller()."
        )

    def format_report(self) -> str:
        """
        A readable summary of the last discovery run: the folders searched,
        what each imported module registered, and why classes were skipped.
        Logged at startup when DEBUG is on.
        """
        lines = ["Auto-discovery (shown because DEBUG is on):"]
        for kind in self.report:
            if not kind.modules:
                searched = ", ".join(kind.folders) or "no discovery folder exists"
                lines.append(f"  {kind.label}: no modules found ({searched})")
            else:
                lines.append(f"  {kind.label} ({', '.join(kind.folders)}):")
                for finding in kind.modules:
                    found = ", ".join(finding.registered) or "nothing registered"
                    if finding.skipped:
                        found += f"; skipped {', '.join(finding.skipped)}"
                    lines.append(f"    {finding.path}: {found}")
            for folder in kind.missing_configured:
                lines.append(
                    f"    {kind.config_option}: folder {folder!r} does not exist"
                )
        return "\n".join(lines)
