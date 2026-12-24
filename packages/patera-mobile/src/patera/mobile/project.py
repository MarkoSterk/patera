"""
The app project that Briefcase builds.

Briefcase needs a project of its own: its settings in a pyproject.toml, the
app's main module and the sources. The ``mobile:`` commands write it to
``build/mobile/android`` and ``build/mobile/ios`` at every run, from the
application, mobile.toml and mobile.env; nothing in there is for editing.
"""

from __future__ import annotations

import ast
import hashlib
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any, Optional

from patera.embedded.files import application_package, package_excludes, package_files

from .envfile import DEFAULT_ENV_FILE, env_file_problem, secret_warnings
from .mobile import mobile_configs
from .phone_builds import PYTHON_VERSION
from .project_file import DEFAULT_CONFIG_FILE, MobileProject, read_project, toml_value
from .requirements import NOT_ON_PHONES, build_local_wheels, phone_requirements

SYSTEMS = ("android", "ios")
BUILD_FOLDER = Path("build") / "mobile"
OUTPUT_FOLDER = Path("dist") / "mobile"

#: The versions patera-mobile is tested with.
BRIEFCASE_VERSION = "0.4.8"
TOGA_VERSION = "0.6.0"

MISSING_BRIEFCASE = (
    f"Building phone apps needs Briefcase {BRIEFCASE_VERSION}: "
    'pip install "patera-mobile[briefcase]"'
)

#: How Briefcase spells the systems.
_BRIEFCASE_NAME = {"android": "android", "ios": "iOS"}

#: Toga's web view on Android subclasses Java classes: they must be known
#: when the app is built. So must patera-mobile's own (see _android.py).
_STATIC_PROXIES = (
    "toga_android.widgets.internal.webview",
    "patera.mobile._android_dialogs",
)

#: iOS lets the user take a photo or video for every file input of a page, and
#: ends an app that does not say why it uses the camera and the microphone.
_IOS_FILE_INPUTS = {
    "camera": "To take a photo or video when you choose a file.",
    "microphone": "To record sound with a video when you choose a file.",
}

_MAIN = '''\
"""Written by patera-mobile."""

from patera.mobile import run_on_phone

from {module} import {name}

if __name__ == "__main__":
    run_on_phone({name})
'''

_ICON_SIZES: dict[str, dict[str, tuple[int, ...]]] = {
    "android": {
        "round": (48, 72, 96, 144, 192),
        "square": (48, 72, 96, 144, 192, 320, 480, 640, 960, 1280),
        "adaptive": (108, 162, 216, 324, 432),
    },
    "ios": {
        "": (20, 29, 40, 58, 60, 76, 80, 87, 120, 152, 167, 180, 640, 1024, 1280, 1920)
    },
}


def check_system(system: str) -> str:
    name = system.lower()
    if name not in SYSTEMS:
        raise ValueError(f"The system must be 'android' or 'ios', not {system!r}.")
    return name


def check_tools() -> None:
    """Stops when this Python cannot build phone apps."""
    if sys.version_info[:2] != PYTHON_VERSION:
        wanted = ".".join(str(part) for part in PYTHON_VERSION)
        raise RuntimeError(
            f"Phone apps are built with Python {wanted}, which their packages with "
            f"compiled code are made for. This is Python {sys.version.split()[0]}."
        )
    if importlib.util.find_spec("briefcase") is None:
        raise RuntimeError(MISSING_BRIEFCASE)


class AppProject:
    """The Briefcase project of one application for one system."""

    def __init__(self, app: Any, system: str, root: Optional[Path] = None) -> None:
        self.app = app
        self.system = check_system(system)
        self.root = (root or Path.cwd()).resolve()
        self.folder = self.root / BUILD_FOLDER / self.system
        self.project: MobileProject = read_project(self.root / DEFAULT_CONFIG_FILE)
        self.package, self.package_folder = application_package(app)
        if self.project.module == self.package:
            raise ValueError(
                f"The last part of identifier in {DEFAULT_CONFIG_FILE} names the app's "
                f"main module, and {self.package!r} is the application's own package. "
                f'Use for example "{self.project.identifier}mobile".'
            )

    # ---- checking -------------------------------------------------------------------

    def check(self) -> None:
        """Stops when the app could not start on the phone; prints warnings."""
        problem = env_file_problem(self.app, self.root)
        if problem:
            raise RuntimeError(problem)
        imports = self.imports_not_on_phones()
        if imports:
            raise RuntimeError(
                "Phones do not have these modules, so the app would not start:\n"
                + "\n".join(f"  {where} imports {module}" for where, module in imports)
                + '\nImport them only where sys.platform is not "android" or "ios".'
            )
        for warning in secret_warnings(self.root):
            print(f"Warning: {warning}", file=sys.stderr)
        if self.project.identifier.startswith("com.example."):
            print(
                f"Warning: identifier in {DEFAULT_CONFIG_FILE} is still an example. "
                "Change it before you give the app to anyone.",
                file=sys.stderr,
            )

    def files(self) -> list[tuple[Path, Path]]:
        """The application's files, and where they go in the app."""
        excludes = [
            *package_excludes(self.app, self.package_folder),
            *self.project.excludes,
        ]
        return [
            (Path(source), Path(target) / Path(source).name)
            for source, target in package_files(
                str(self.package_folder.parent), self.package, excludes
            )
        ]

    def imports_not_on_phones(self) -> list[tuple[str, str]]:
        """Imports of desktop packages that run whenever their module is imported."""
        modules = {"webview" if n == "pywebview" else n for n in NOT_ON_PHONES}
        modules = {name.replace("-", ".") for name in modules}
        found = []
        for source, target in self.files():
            if source.suffix != ".py":
                continue
            try:
                body = ast.parse(source.read_bytes()).body
            except SyntaxError:
                continue
            for node in body:
                if isinstance(node, ast.Import):
                    names = [alias.name for alias in node.names]
                elif isinstance(node, ast.ImportFrom) and not node.level:
                    names = [f"{node.module}.{alias.name}" for alias in node.names]
                else:
                    continue
                for name in names:
                    parts = name.split(".")
                    prefixes = {".".join(parts[:n]) for n in range(1, len(parts) + 1)}
                    for module in sorted(prefixes & modules)[:1]:
                        found.append((f"{target.as_posix()}:{node.lineno}", module))
        return list(dict.fromkeys(found))

    # ---- writing --------------------------------------------------------------------

    def write(self) -> None:
        """Writes the project, without touching what Briefcase made from it."""
        requirements = phone_requirements(
            self.root,
            self.system,
            self.project.requirements,
            self.project.wheels,
        )
        for note in requirements.notes:
            print(note, flush=True)
        for name in ("src", "wheels", "local", "icons"):
            shutil.rmtree(self.folder / name, ignore_errors=True)

        main = self.folder / "src" / self.project.module
        main.mkdir(parents=True)
        app_class = type(self.app)
        (main / "__init__.py").touch()
        (main / "__main__.py").write_text(
            _MAIN.format(module=app_class.__module__, name=app_class.__qualname__),
            encoding="utf-8",
        )
        if (self.root / DEFAULT_ENV_FILE).is_file():
            shutil.copyfile(self.root / DEFAULT_ENV_FILE, main / DEFAULT_ENV_FILE)
        for source, target in self.files():
            copy = self.folder / "src" / target
            copy.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source, copy)

        wheels = self.folder / "wheels"
        wheels.mkdir()
        for wheel in requirements.wheels:
            shutil.copyfile(wheel, wheels / wheel.name)
        local = build_local_wheels(requirements.local, self.folder / "local")
        constraints = self.folder / "constraints.txt"
        constraints.write_text(
            "\n".join(requirements.constraints) + "\n", encoding="utf-8"
        )
        self._write_icons()
        settings = self._settings(
            [*(str(wheel) for wheel in local), *requirements.requires],
            ["--find-links", str(wheels), "--constraint", str(constraints)],
        )
        (self.folder / "pyproject.toml").write_text(
            _pyproject(self.project, settings), encoding="utf-8"
        )

    def _settings(
        self, requires: list[str], installer_args: list[str]
    ) -> dict[str, Any]:
        """The app's Briefcase settings."""
        project = self.project
        settings: dict[str, Any] = {
            "formal_name": project.name or str(self.app.app_name),
            "description": project.description or str(self.app.app_name),
            "sources": [f"src/{project.module}", f"src/{self.package}"],
            "requires": requires,
            "requirement_installer_args": installer_args,
            "permission": {
                **(_IOS_FILE_INPUTS if self.system == "ios" else {}),
                **project.permissions,
            },
            "build": str(project.build),
            "version": app_version(self.app, project),
        }
        if project.icon:
            settings["icon"] = (
                f"icons/{project.app_name}"
                if project.icon.lower().endswith(".png")
                else os.path.relpath(self.root / project.icon, self.folder)
            )
        color = self._background_color()
        settings["splash_background_color"] = color
        if self.system == "android":
            settings["requires"].append(f"toga-android=={TOGA_VERSION}")
            settings |= {
                # The status bar gets the color of the page.
                "primary_color_dark": color,
                "base_theme": "Theme.Material3.DayNight",
                "build_gradle_dependencies": [
                    "com.google.android.material:material:1.13.0",
                    "androidx.webkit:webkit:1.15.0",
                ],
                "build_gradle_extra_content": "".join(
                    f'chaquopy.defaultConfig.staticProxy("{module}")\n'
                    for module in _STATIC_PROXIES
                ),
            }
        else:
            settings["requires"].append(f"toga-iOS=={TOGA_VERSION}")
        own = dict(project.briefcase)
        both = {key: own[key] for key in own if key not in ("android", "iOS")}
        for more in (both, own.get(_BRIEFCASE_NAME[self.system], {})):
            _merge(settings, more)
        return settings

    def _background_color(self) -> str:
        from dotenv import dotenv_values

        env_file = self.root / DEFAULT_ENV_FILE
        values = dotenv_values(env_file) if env_file.is_file() else {}
        return (
            values.get("PATERA_MOBILE__BACKGROUND_COLOR")
            or mobile_configs(self.app).BACKGROUND_COLOR
        )

    def _write_icons(self) -> None:
        """Every size Briefcase wants, from one image."""
        icon = self.project.icon
        if not icon or not icon.lower().endswith(".png"):
            return
        source = self.root / icon
        if not source.is_file():
            raise FileNotFoundError(
                f"icon in {DEFAULT_CONFIG_FILE}: there is no {source}."
            )
        try:
            from PIL import Image  # type: ignore[import-not-found, unused-ignore]
        except ImportError:
            raise RuntimeError(
                "Making the app's icons from one image needs Pillow: pip install pillow"
            ) from None
        folder = self.folder / "icons"
        folder.mkdir()
        with Image.open(source) as opened:
            if opened.width != opened.height or opened.width < 1024:
                raise ValueError(
                    f"icon in {DEFAULT_CONFIG_FILE}: {source} is {opened.width}x"
                    f"{opened.height} pixels; it must be square and at least 1024 wide."
                )
            image = opened.convert("RGBA")
            for variant, sizes in _ICON_SIZES[self.system].items():
                for size in sizes:
                    parts = [self.project.app_name, variant, str(size)]
                    name = "-".join(part for part in parts if part) + ".png"
                    # The phone cuts the edges off an adaptive icon: a third of it.
                    inner = size * 2 // 3 if variant == "adaptive" else size
                    canvas = Image.new("RGBA", (size, size), (0, 0, 0, 0))
                    offset = (size - inner) // 2
                    canvas.paste(image.resize((inner, inner)), (offset, offset))
                    if self.system == "ios":  # which allows no transparency
                        solid = Image.new("RGB", canvas.size, self._background_color())
                        solid.paste(canvas, mask=canvas.getchannel("A"))
                        canvas = solid
                    canvas.save(folder / name)

    # ---- Briefcase ------------------------------------------------------------------

    @property
    def bundle(self) -> Path:
        """The Gradle or Xcode project Briefcase makes."""
        kind = "gradle" if self.system == "android" else "xcode"
        return self.folder / "build" / self.project.app_name / self.system / kind

    def _licence_missing(self) -> bool:
        """
        Whether Briefcase still has to ask the developer to accept the Android
        licences. Only they can, so without a terminal the build stops here.
        """
        from .check import ANDROID_SETUP, android_licence_accepted

        if self.system != "android" or android_licence_accepted():
            return False
        if not sys.stdin.isatty():
            raise RuntimeError(
                "The Android SDK is not installed, or its licences are not accepted "
                f"yet.\n{ANDROID_SETUP}"
            )
        return True

    def create_or_update(self) -> None:
        """
        Makes the Gradle or Xcode project, or brings the one of the last run up
        to date, which is much faster. A change of anything but the sources and
        requirements makes a new one.
        """
        text = (self.folder / "pyproject.toml").read_text(encoding="utf-8")
        content = [
            line for line in text.splitlines() if not line.startswith("requires")
        ]
        icons = sorted((self.folder / "icons").glob("*"))
        made_from = _digest(
            "\n".join([BRIEFCASE_VERSION, *content]).encode(),
            *(icon.read_bytes() for icon in icons),
        )
        installed = _digest(
            text.encode(),
            (self.folder / "constraints.txt").read_bytes(),
            *(
                path.read_bytes()
                for name in ("wheels", "local")
                for path in sorted((self.folder / name).rglob("*.whl"))
            ),
        )
        state_file = self.folder / "state.json"
        try:
            state = json.loads(state_file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            state = {}
        state_file.unlink(missing_ok=True)
        if state.get("made_from") != made_from or not self.bundle.is_dir():
            shutil.rmtree(self.folder / "build", ignore_errors=True)
            self.briefcase("create", ask=self._licence_missing())
        elif state.get("installed") != installed:
            self.briefcase("update", "--update-requirements")
        else:
            self.briefcase("update")
        state_file.write_text(
            json.dumps({"made_from": made_from, "installed": installed}),
            encoding="utf-8",
        )

    def briefcase(self, command: str, *arguments: str, ask: bool = False) -> None:
        """Runs a Briefcase command for the project; ``ask`` lets it ask questions."""
        environment = {
            name: value
            for name, value in os.environ.items()
            # The project's settings are none of the app's build's business.
            if name != "PYTHONPATH" and not name.startswith("PATERA_")
        }
        line = [
            *(sys.executable, "-m", "briefcase", command),
            *(_BRIEFCASE_NAME[self.system], *arguments),
        ]
        if not ask:
            line.append("--no-input")
        result = subprocess.run(line, cwd=self.folder, env=environment, check=False)
        if result.returncode != 0:
            raise RuntimeError(
                f"Briefcase failed with exit code {result.returncode} "
                f"(briefcase {command} in {self.folder})."
            )

    def prepare(self) -> None:
        """Everything before the build itself."""
        check_tools()
        self.check()
        self._licence_missing()
        self.write()
        self.create_or_update()

    def run(self, device: str = "") -> None:
        """Builds the app, installs it on a device and shows its log."""
        self.prepare()
        asks = sys.stdin.isatty()
        arguments = ["--device", device] if device else []
        self.briefcase("build")
        if self.system == "ios":
            print(
                "Briefcase removes the app and its data before it installs it again.",
                flush=True,
            )
        self.briefcase("run", "--no-update", *arguments, ask=asks)

    def package_app(self, kind: str = "") -> Path:
        """
        Builds the app for release, unsigned, and returns the file to sign and
        upload; for iOS the Xcode project, in which that is done.
        """
        kinds = ("aab", "apk", "debug-apk") if self.system == "android" else ("xcode",)
        kind = kind or kinds[0]
        if kind not in kinds:
            raise ValueError(
                f"The kind must be one of {', '.join(kinds)}, not {kind!r}."
            )
        self.prepare()
        if self.system == "ios":
            return self._check_release_build()
        shutil.rmtree(self.folder / "dist", ignore_errors=True)
        self.briefcase("package", "--packaging-format", kind)
        made = [path for path in (self.folder / "dist").iterdir() if path.is_file()]
        if len(made) != 1:
            raise RuntimeError(
                f"Briefcase made no {kind} file in {self.folder / 'dist'}."
            )
        output = self.root / OUTPUT_FOLDER
        output.mkdir(parents=True, exist_ok=True)
        return made[0].replace(output / made[0].name)

    def _check_release_build(self) -> Path:
        """
        Builds the app for phones without signing it: what is left to do in
        Xcode, with the developer's account, is signing and uploading.
        """
        xcode_project = next(self.bundle.glob("*.xcodeproj"))
        result = subprocess.run(
            [
                *("xcodebuild", "-project", str(xcode_project)),
                *("-scheme", xcode_project.stem, "-configuration", "Release"),
                *("-destination", "generic/platform=iOS", "-quiet"),
                *("-derivedDataPath", str(self.folder / "release")),
                # "-" is a signature without an identity, for Python's modules.
                *("CODE_SIGNING_ALLOWED=NO", "EXPANDED_CODE_SIGN_IDENTITY=-"),
                "build",
            ],
            check=False,
        )
        if result.returncode != 0:
            raise RuntimeError(
                f"Xcode could not build the app (exit code {result.returncode})."
            )
        return xcode_project


def _merge(settings: dict[str, Any], more: dict[str, Any]) -> None:
    """Adds ``more`` to ``settings``: lists and tables grow, the rest is replaced."""
    for key, value in more.items():
        old = settings.get(key)
        if isinstance(old, list) and isinstance(value, list):
            settings[key] = [*old, *value]
        elif isinstance(old, dict) and isinstance(value, dict):
            _merge(old, value)
        elif key == "build_gradle_extra_content" and old:
            settings[key] = f"{old}{value}\n"
        else:
            settings[key] = value


def _pyproject(project: MobileProject, settings: dict[str, Any]) -> str:
    lines = [
        "# Written by patera-mobile at every run: edit mobile.toml instead.",
        "[tool.briefcase]",
        f"project_name = {toml_value(settings['formal_name'])}",
        f"bundle = {toml_value(project.bundle)}",
        f"version = {toml_value(settings.pop('version'))}",
        'license = "LicenseRef-Proprietary"',
        "license-files = []",
    ]
    if project.author:
        lines.append(f"author = {toml_value(project.author)}")
    lines += ["", f"[tool.briefcase.app.{toml_value(project.app_name)}]"]
    # One line for each setting; create_or_update() relies on it.
    lines += [
        f"{toml_value(key)[1:-1]} = {toml_value(v)}" for key, v in settings.items()
    ]
    return "\n".join(lines) + "\n"


def _digest(*parts: bytes) -> str:
    digest = hashlib.sha256()
    for part in parts:
        digest.update(hashlib.sha256(part).digest())
    return digest.hexdigest()


def app_version(app: Any, project: MobileProject) -> str:
    """The app's version: mobile.toml's or the application's own."""
    version = project.version or str(app.configs.VERSION)
    if not re.fullmatch(r"\d+(\.\d+){0,2}", version):
        raise ValueError(
            f"Stores accept versions of one to three numbers only, not {version!r}. "
            f"Set version in {DEFAULT_CONFIG_FILE}."
        )
    return version
