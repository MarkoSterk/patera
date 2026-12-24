"""
``mobile:check``: is this computer, and the project, ready to build the app?

It only looks. What is missing is for the developer to install, and
licences are for them to accept: each problem comes with the command.
"""

from __future__ import annotations

import importlib.metadata
import os
import re
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Optional

from .envfile import env_file_problem
from .phone_builds import PYTHON_VERSION
from .project import (
    BRIEFCASE_VERSION,
    SYSTEMS,
    AppProject,
    app_version,
    check_system,
)
from .requirements import phone_requirements


@dataclass(frozen=True)
class Result:
    """One thing checked: it is there, or ``help`` says what to do."""

    ok: bool
    name: str
    text: str
    help: str = ""

    def __str__(self) -> str:
        line = f"{'ok     ' if self.ok else 'MISSING'}  {self.name}: {self.text}"
        help_lines = "".join(f"\n           {row}" for row in self.help.splitlines())
        return line + help_lines


def _output(*command: str) -> tuple[int, str]:
    """Exit code and output of a command; 127 when there is no such program."""
    try:
        result = subprocess.run(
            command, capture_output=True, text=True, timeout=60, check=False
        )
    except (OSError, subprocess.TimeoutExpired) as error:
        return 127, str(error)
    return result.returncode, (result.stdout + result.stderr).strip()


# ---- this Python ------------------------------------------------------------------


def _python() -> Result:
    wanted = ".".join(str(part) for part in PYTHON_VERSION)
    return Result(
        sys.version_info[:2] == PYTHON_VERSION,
        "Python",
        sys.version.split()[0],
        ""
        if sys.version_info[:2] == PYTHON_VERSION
        else f"Phone apps are built with Python {wanted}: make the project's "
        f"environment with it.",
    )


def _briefcase() -> Result:
    try:
        version = importlib.metadata.version("briefcase")
    except importlib.metadata.PackageNotFoundError:
        version = "not installed"
    ok = version == BRIEFCASE_VERSION
    return Result(
        ok,
        "Briefcase",
        version,
        ""
        if ok
        else f"patera-mobile is tested with {BRIEFCASE_VERSION}:\n"
        'pip install "patera-mobile[briefcase]"',
    )


# ---- Android ----------------------------------------------------------------------


def _briefcase_tools() -> Path:
    """The folder Briefcase installs its own tools in."""
    home = os.environ.get("BRIEFCASE_HOME")
    if home:
        return Path(home) / "tools"
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Caches" / "org.beeware.briefcase" / "tools"
    if sys.platform == "win32":
        base = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")
        return base / "BeeWare" / "briefcase" / "Cache" / "tools"
    base = Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache")
    return base / "briefcase" / "tools"


def android_sdk() -> Optional[Path]:
    """The Android SDK that Briefcase will use, if there is one."""
    named = os.environ.get("ANDROID_HOME") or os.environ.get("ANDROID_SDK_ROOT")
    for folder in (Path(named) if named else None, _briefcase_tools() / "android_sdk"):
        if folder is not None and (folder / "cmdline-tools").is_dir():
            return folder
    return None


def android_licence_accepted() -> bool:
    sdk = android_sdk()
    return sdk is not None and (sdk / "licenses" / "android-sdk-license").is_file()


ANDROID_SETUP = (
    "Briefcase downloads it the first time (several gigabytes) and then asks you\n"
    "to read and accept Google's licences. Run this in a terminal:\n"
    "patera cli mobile:run android"
)


def _licence_command(sdk: Path) -> str:
    managers = sorted((sdk / "cmdline-tools").glob("*/bin/sdkmanager*"))
    return (
        f'"{managers[-1]}" --licenses' if managers else "patera cli mobile:run android"
    )


def _android() -> list[Result]:
    results = []
    java = _briefcase_tools() / "java17"
    java_home = os.environ.get("JAVA_HOME")
    found = str(java) if java.is_dir() else java_home or ""
    results.append(
        Result(
            True,
            "Java 17",
            found or "not installed yet; Briefcase downloads it the first time",
        )
    )
    sdk = android_sdk()
    if sdk is None:
        results.append(Result(False, "Android SDK", "not found", ANDROID_SETUP))
        return results
    results.append(Result(True, "Android SDK", str(sdk)))
    accepted = android_licence_accepted()
    results.append(
        Result(
            accepted,
            "Android licences",
            "accepted" if accepted else "not accepted yet",
            ""
            if accepted
            else f"Read them and accept them if you agree:\n{_licence_command(sdk)}",
        )
    )
    suffix = ".exe" if sys.platform == "win32" else ""
    _, devices = _output(str(sdk / "platform-tools" / f"adb{suffix}"), "devices")
    connected = re.findall(r"^(\S+)\s+device$", devices, re.MULTILINE)
    code, avds = _output(str(sdk / "emulator" / f"emulator{suffix}"), "-list-avds")
    emulators = [
        line
        for line in avds.splitlines()
        if code == 0 and re.fullmatch(r"[\w.-]+", line)
    ]
    found = ", ".join([*connected, *(name for name in emulators)])
    results.append(
        Result(
            bool(found),
            "Android phones and emulators",
            found or "none",
            ""
            if found
            else "Connect a phone with USB debugging on, or let Briefcase make an\n"
            "emulator. Run this in a terminal and choose to create one:\n"
            "patera cli mobile:run android",
        )
    )
    return results


# ---- iOS --------------------------------------------------------------------------


def _ios() -> list[Result]:
    if sys.platform != "darwin":
        return [
            Result(False, "macOS", "this is another system", "iOS apps need a Mac.")
        ]
    code, folder = _output("xcode-select", "-p")
    if code != 0 or "CommandLineTools" in folder or shutil.which("xcodebuild") is None:
        return [
            Result(
                False,
                "Xcode",
                "not found",
                "Install Xcode from the App Store, open it once, then run:\n"
                "sudo xcode-select --switch /Applications/Xcode.app",
            )
        ]
    code, version = _output("xcodebuild", "-version")
    if code != 0:
        licence = code == 69 or "license" in version.lower()
        return [
            Result(
                False,
                "Xcode",
                "its licence is not accepted yet" if licence else "does not run",
                "Read it and accept it if you agree:\nsudo xcodebuild -license"
                if licence
                else version,
            )
        ]
    _, simulators = _output("xcrun", "simctl", "list", "devices", "available")
    count = len(re.findall(r"^\s+iPhone .*\([0-9A-F-]{36}\)", simulators, re.MULTILINE))
    return [
        Result(True, "Xcode", version.replace("\n", ", ")),
        Result(
            count > 0,
            "iPhone simulators",
            str(count) if count else "none",
            ""
            if count
            else "Download one, several gigabytes:\nxcodebuild -downloadPlatform iOS",
        ),
    ]


# ---- the project ------------------------------------------------------------------


def _try(name: str, check: Callable[[], str]) -> Result:
    try:
        return Result(True, name, check())
    except Exception as error:
        first, *rest = str(error).splitlines() or [type(error).__name__]
        return Result(False, name, first, "\n".join(rest))


def _project(app: Any, root: Path, systems: tuple[str, ...]) -> list[Result]:
    def config() -> str:
        project = AppProject(app, systems[0], root)
        version = app_version(app, project.project)
        found = project.imports_not_on_phones()
        if found:
            raise RuntimeError(
                "the application imports modules phones do not have\n"
                + "\n".join(f"{where} imports {module}" for where, module in found)
            )
        return f"{project.project.identifier} {version}"

    def settings() -> str:
        problem = env_file_problem(app, root)
        if problem:
            raise RuntimeError(problem)
        return "every required setting has a value"

    def packages(system: str) -> Callable[[], str]:
        def check() -> str:
            project = AppProject(app, system, root).project
            found = phone_requirements(
                root, system, project.requirements, project.wheels
            )
            return (
                f"{len(found.constraints) + len(found.local)} packages, all available"
            )

        return check

    results = [_try("mobile.toml", config), _try("mobile.env", settings)]
    if results[0].ok and sys.version_info[:2] == PYTHON_VERSION:
        results += [
            _try(f"Packages for {system}", packages(system)) for system in systems
        ]
    return results


def check(app: Any, system: str = "", root: Optional[Path] = None) -> list[Result]:
    """Everything the commands need for ``system``, or for both."""
    systems = (check_system(system),) if system else SYSTEMS
    results = [_python(), _briefcase()]
    if "android" in systems:
        results += _android()
    if "ios" in systems:
        results += _ios()
    return results + _project(app, (root or Path.cwd()).resolve(), systems)
