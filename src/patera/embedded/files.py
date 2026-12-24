"""
Which files of an application go into a packaged program.
"""

from __future__ import annotations

import fnmatch
import importlib.util
import os
import sys
from pathlib import Path
from typing import Any

#: Files and folders of the application package that are not copied into the
#: program: what running or developing the application leaves there. A name
#: pattern matches a file or folder anywhere in the package; a pattern with
#: "/" matches the path from the package folder (``"static/uploads"``).
PACKAGE_EXCLUDES = (
    "__pycache__",
    "*.pyc",
    "*.pyo",
    "logs",
    "*.log",
    "*.db",
    "*.sqlite",
    "*.sqlite3",
    "*.db-journal",
    "*.sqlite-journal",
    "*-wal",
    "*-shm",
    ".env",
    ".env.*",
    ".pytest_cache",
    ".mypy_cache",
    ".ruff_cache",
    ".venv",
    ".git",
    ".DS_Store",
    "desktop.ini",
)


def package_excludes(app: Any, package_folder: Path) -> list[str]:
    """PACKAGE_EXCLUDES and the application's own log files, when they are
    in its package (``LOG_FILES.PATH``)."""
    excludes = list(PACKAGE_EXCLUDES)
    log_file = Path(app.log_files.path).resolve()
    if not log_file.is_relative_to(package_folder):
        return excludes
    log_folder = log_file.parent.relative_to(package_folder)
    if log_folder.parts:
        pattern = (
            log_folder.as_posix() if len(log_folder.parts) > 1 else log_folder.name
        )
        names = [pattern]
    else:
        # In the package folder itself: the file and its rotated copies.
        names = [log_file.name, f"{log_file.stem}.*{log_file.suffix}"]
    excludes += [name for name in names if name not in excludes]
    return excludes


def _excluded(relative: Path, excludes: Any) -> bool:
    path = relative.as_posix()
    for pattern in excludes:
        if "/" in pattern:
            if fnmatch.fnmatch(path, pattern.strip("/")):
                return True
        elif fnmatch.fnmatch(relative.name, pattern):
            return True
    return False


def package_files(parent: str, package: str, excludes: Any) -> list[tuple[str, str]]:
    """
    The files of the package ``package`` in the folder ``parent``, without
    the ones ``excludes`` matches (see PACKAGE_EXCLUDES), as PyInstaller
    data entries: (file, folder in the program). Spec files of patera-desktop
    call it.
    """
    root = Path(parent) / package
    files: list[tuple[str, str]] = []
    for folder, folders, names in os.walk(root):
        relative_folder = Path(folder).relative_to(root)
        folders[:] = sorted(
            name for name in folders if not _excluded(relative_folder / name, excludes)
        )
        target = (Path(package) / relative_folder).as_posix()
        for name in sorted(names):
            if not _excluded(relative_folder / name, excludes):
                files.append((str(Path(folder) / name), target))
    return files


def application_package(app: Any) -> tuple[str, Path]:
    """The name and folder of the package that contains the application."""
    package_name = type(app).__module__.split(".")[0]
    package = sys.modules.get(package_name)
    paths = list(getattr(package, "__path__", []) or [])
    if not paths:
        raise RuntimeError(
            f"The application class is in the module {package_name!r}, which is "
            "not a package. Packaging copies the application's package (the "
            "folder with its controllers and templates), so put the class in one, "
            "for example app/__init__.py."
        )
    return package_name, Path(paths[0]).resolve()


def patera_data_packages(app: Any) -> list[str]:
    """
    The Patera packages whose files (templates, static files) the
    application needs: the core and the extensions it uses.
    """
    packages = {"patera"}
    for extension in app.extensions.values():
        for cls in type(extension).__mro__:
            parts = cls.__module__.split(".")
            if parts[0] == "patera" and len(parts) > 1:
                name = f"patera.{parts[1]}"
                spec = importlib.util.find_spec(name)
                if spec is not None and spec.submodule_search_locations:
                    packages.add(name)
    return sorted(packages)
