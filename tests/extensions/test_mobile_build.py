"""
The ``mobile:`` commands: what goes into the app, and what stops a build.
Nothing here runs Briefcase or uses the network.
"""

from __future__ import annotations

import hashlib
import importlib
import importlib.metadata
import io
import json
import sys
import tomllib
import types
import zipfile
from pathlib import Path
from typing import Any

import pytest

pytest.importorskip("patera.mobile")

from patera.mobile import check, phone_builds, project, requirements  # noqa: E402
from patera.mobile.envfile import secret_warnings  # noqa: E402
from patera.mobile.project import AppProject  # noqa: E402
from patera.mobile.project_file import (  # noqa: E402
    MobileProject,
    read_project,
    toml_value,
    write_config_file,
)

pytestmark = pytest.mark.integration

SERVER = """
from typing import Optional

from patera import BaseConfig, Patera, app
from patera.mobile import Mobile, MobileConfig


class Config(BaseConfig):
    BASE_PATH: str = __file__
    APP_NAME: str = "Field Notes"
    VERSION: str = "1.2.0"
    STARTUP_BANNER: bool = False
    MOBILE: MobileConfig = MobileConfig(BACKGROUND_COLOR="#102030")
    # required settings


@app(__name__, configs=Config)
class App(Patera):
    app_extensions = [Mobile]
"""
TOML = 'identifier = "org.example.fieldnotes"\n'


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    def refuse(url: Any, **_: Any) -> None:
        pytest.fail(f"asked the network for {url}")

    monkeypatch.setattr("urllib.request.urlopen", refuse)


@pytest.fixture
def field_notes(make_app, tmp_path, monkeypatch):
    """Makes an application with files of its own, and its project's folder."""
    # As on phones; see the fixture "phone" in test_mobile_runtime.py.
    monkeypatch.setenv("PATERA_DEFAULT_LOGGER__ENQUEUE", "false")
    monkeypatch.setenv("PATERA_LOG_FILES__ENQUEUE", "false")
    root = tmp_path / "project"
    root.mkdir()

    def make(files: Any = (), toml: str = TOML, server: str = SERVER) -> Any:
        name, _ = make_app.package({"server.py": server, **dict(files)})
        (root / "mobile.toml").write_text(toml, encoding="utf-8")
        application = importlib.import_module(f"{name}.server").App()
        return types.SimpleNamespace(
            app=application,
            name=name,
            root=root,
            project=lambda system="android": AppProject(application, system, root),
        )

    return make


# ---- mobile.toml ------------------------------------------------------------------


def test_the_written_configuration_is_valid_and_never_overwritten(
    field_notes, tmp_path
):
    made = field_notes()
    path = write_config_file(made.app, tmp_path / "new" / "mobile.toml")
    read = read_project(path)
    assert read.identifier == "com.example.fieldnotes" and read.build == 1
    path.write_text("mine")
    with pytest.raises(FileExistsError, match="already exists"):
        write_config_file(made.app, path)
    assert path.read_text() == "mine"


@pytest.mark.parametrize(
    ("line", "message"),
    [
        ('identifier = "Notes"', "domain name"),
        ('identifier = "com.Example.notes"', "lowercase"),
        ('identifier = "com.example.json"', "taken by Python"),
        ('identifier = "com.example.class"', "taken by Python"),
        ('identifier = "a.b"\nversion = "1.0b1"', "one to three numbers"),
        ('identifier = "a.b"\nbuild = 0', "build"),
        ('identifier = "a.b"\nicn = "x"', "icn"),
        ('identifier = "a.b"\n[permissions]\nmoney = "x"', "money"),
        ('identifier = "a.b"\n[briefcase]\nsources = []', "patera-mobile sets it"),
        ('identifier = "a.b"\n[briefcase.iOS]\nversion = "2"', "patera-mobile sets"),
        ("identifier = ", "not a valid TOML file"),
        ("", "identifier"),
    ],
)
def test_mistakes_in_the_configuration(tmp_path, line, message):
    (tmp_path / "mobile.toml").write_text(line)
    with pytest.raises(ValueError, match=message):
        read_project(tmp_path / "mobile.toml")


def test_a_missing_configuration_names_the_command(tmp_path):
    with pytest.raises(FileNotFoundError, match="mobile:config"):
        read_project(tmp_path / "mobile.toml")


def test_the_main_module_must_not_hide_the_application(field_notes, monkeypatch):
    made = field_notes()
    package = ("fieldnotes", made.root)
    monkeypatch.setattr(project, "application_package", lambda app: package)
    with pytest.raises(ValueError, match="org.example.fieldnotesmobile"):
        made.project()


@pytest.mark.parametrize(
    "value",
    ['a "quoted" \\ line\nnext', "Žiga \x7f", True, 3, [1, "b"], {"a b": {"c": []}}],
)
def test_values_survive_toml(value):
    assert tomllib.loads(f"x = {toml_value(value)}")["x"] == value


# ---- what goes into the app ----------------------------------------------------------


@pytest.fixture
def no_packages(monkeypatch):
    """Writes projects without looking for packages."""
    found = requirements.PhoneRequirements(["patera"], ["patera==1.0"], [], {})
    monkeypatch.setattr(project, "phone_requirements", lambda *args: found)
    monkeypatch.setattr(project, "build_local_wheels", lambda local, output: [])


def test_no_secrets_databases_or_logs_are_copied(field_notes, no_packages):
    made = field_notes(
        {
            "templates/page.html": "page",
            "static/app.css": "css",
            "static/uploads/photo.txt": "a user's",
            ".env": "SECRET=1",
            ".env.production": "SECRET=2",
            "data/app.db": "db",
            "data/app.sqlite3": "db",
            "data/app.db-journal": "db",
            "logs/today.log": "log",
        },
        toml=TOML + 'excludes = ["static/uploads"]\n',
    )
    (made.root / ".env").write_text("PATERA_SECRET_KEY=of-development")
    (made.root / "mobile.env").write_text("PATERA_MOBILE__TITLE=Notes")
    built = made.project()
    built.write()

    sources = built.folder / "src"
    copied = {p.relative_to(sources).as_posix() for p in sources.rglob("*")}
    files = {name for name in copied if (sources / name).is_file()}
    assert {f"{made.name}/templates/page.html", f"{made.name}/static/app.css"} <= files
    assert "fieldnotes/mobile.env" in files
    allowed = (".py", ".html", ".css", "/mobile.env")
    assert [name for name in files if not name.endswith(allowed)] == []
    everything = [p for p in built.folder.rglob("*") if p.is_file()]
    assert not [p for p in everything if b"of-development" in p.read_bytes()]
    main = (sources / "fieldnotes" / "__main__.py").read_text()
    assert f"from {made.name}.server import App" in main
    compile(main, "__main__.py", "exec")


def test_files_of_the_last_run_do_not_stay(field_notes, no_packages):
    made = field_notes({"old.py": "", "new.py": ""})
    built = made.project()
    built.write()
    (built.package_folder / "old.py").unlink()
    kept = built.folder / "build" / "gradle"
    kept.mkdir(parents=True)
    built.write()
    assert not (built.folder / "src" / made.name / "old.py").exists()
    assert (built.folder / "src" / made.name / "new.py").exists() and kept.is_dir()


def test_the_settings_for_briefcase(field_notes, no_packages):
    made = field_notes(
        toml=TOML
        + """
build = 7
author = "Žiga \\"Z\\""
[permissions]
camera = "To scan tickets."
[briefcase]
requires = ["both"]
[briefcase.android]
min_os_version = "26"
build_gradle_extra_content = "// mine"
[briefcase.iOS]
info.UIRequiresFullScreen = true
info.NSMicrophoneUsageDescription = "To record a note."
"""
    )
    read = {}
    for system in ("android", "ios"):
        built = made.project(system)
        built.write()
        text = (built.folder / "pyproject.toml").read_text(encoding="utf-8")
        tool = tomllib.loads(text)["tool"]["briefcase"]
        assert tool["bundle"] == "org.example" and tool["version"] == "1.2.0"
        assert tool["author"] == 'Žiga "Z"'
        read[system] = tool["app"]["fieldnotes"]
    android, ios = read["android"], read["ios"]
    for settings in read.values():
        assert settings["formal_name"] == "Field Notes" and settings["build"] == "7"
        assert settings["sources"] == ["src/fieldnotes", f"src/{made.name}"]
        assert {"patera", "both"} <= set(settings["requires"])
        assert settings["permission"]["camera"] == "To scan tickets."
        assert settings["splash_background_color"] == "#102030"
    assert android["min_os_version"] == "26" and "min_os_version" not in ios
    assert android["build_gradle_extra_content"].endswith("// mine\n")
    assert "patera.mobile._android_dialogs" in android["build_gradle_extra_content"]
    assert "microphone" not in android["permission"]
    # Without a reason, iOS ends an app that takes a video for a file input.
    assert ios["permission"]["microphone"]
    # Briefcase prefers a text given for iOS alone.
    assert ios["info"] == {
        "UIRequiresFullScreen": True,
        "NSMicrophoneUsageDescription": "To record a note.",
    }


@pytest.mark.parametrize("version", ["1.2.0rc1", "2026.12.24.1"])
def test_versions_that_stores_refuse(field_notes, version):
    made = field_notes(server=SERVER.replace("1.2.0", version))
    with pytest.raises(ValueError, match="one to three numbers"):
        project.app_version(made.app, made.project().project)


def test_icons_in_every_size(field_notes, no_packages):
    image_module = pytest.importorskip("PIL.Image")
    made = field_notes(toml=TOML + 'icon = "icon.png"\n')
    with pytest.raises(FileNotFoundError, match="icon.png"):
        made.project().write()
    image_module.new("RGBA", (512, 512)).save(made.root / "icon.png")
    with pytest.raises(ValueError, match="512x512"):
        made.project().write()
    image_module.new("RGBA", (1024, 1024), (255, 0, 0, 0)).save(made.root / "icon.png")
    for system, name in (("android", "adaptive-432"), ("ios", "1024")):
        built = made.project(system)
        built.write()
        with image_module.open(
            built.folder / "icons" / f"fieldnotes-{name}.png"
        ) as icon:
            assert icon.size == (int(name.split("-")[-1]),) * 2
            # iOS allows no transparency: the app's background shows instead.
            corner = icon.getpixel((0, 0))
            assert corner == ((0, 0, 0, 0) if system == "android" else (16, 32, 48))


# ---- what stops a build ----------------------------------------------------------------


def test_imports_that_phones_do_not_have(field_notes):
    made = field_notes(
        {
            "views/__init__.py": "",
            "views/window.py": "import os\nfrom patera.desktop import Desktop\n",
            "tools.py": "import webview\nimport psutil, json\n",
            "fine.py": (
                "import sys\nfrom . import tools\nimport patera.mobile\n"
                "if sys.platform == 'darwin':\n    import webview\n"
                "def show():\n    import webview\n"
            ),
            "broken.py": "def (",
        }
    )
    assert sorted(made.project().imports_not_on_phones()) == [
        (f"{made.name}/tools.py:1", "webview"),
        (f"{made.name}/tools.py:2", "psutil"),
        (f"{made.name}/views/window.py:2", "patera.desktop"),
    ]
    with pytest.raises(RuntimeError, match=r"tools.py:1 imports webview"):
        made.project().check()


def test_required_settings_without_a_value(field_notes, monkeypatch):
    monkeypatch.setenv("PATERA_API_URL", "https://only.here")
    made = field_notes(
        server=SERVER.replace("# required settings", "API_URL: str"),
    )
    with pytest.raises(RuntimeError, match="API_URL.*mobile:env"):
        made.project().check()
    (made.root / "mobile.env").write_text("PATERA_API_URL=https://example.com\n")
    made.project().check()


def test_secrets_in_the_settings_file_are_named_not_shown(field_notes, capsys):
    made = field_notes()
    (made.root / "mobile.env").write_text("PATERA_MAIL__PASSWORD=hunter2\n")
    made.project().check()
    printed = "".join(capsys.readouterr())
    assert "PATERA_MAIL__PASSWORD" in printed and "hunter2" not in printed
    assert len(secret_warnings(made.root)) == 1


def test_an_example_identifier_is_mentioned(field_notes, capsys):
    field_notes(toml='identifier = "com.example.notes"').project().check()
    assert "still an example" in capsys.readouterr().err


def test_only_the_developer_accepts_licences(field_notes, monkeypatch, tmp_path):
    made = field_notes()
    for name in ("ANDROID_HOME", "ANDROID_SDK_ROOT"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("BRIEFCASE_HOME", str(tmp_path / "briefcase"))
    monkeypatch.setattr(sys, "stdin", io.StringIO("y\n"))
    with pytest.raises(RuntimeError, match="licences"):
        made.project()._licence_missing()
    assert made.project("ios")._licence_missing() is False

    sdk = tmp_path / "sdk"
    (sdk / "cmdline-tools").mkdir(parents=True)
    monkeypatch.setenv("ANDROID_HOME", str(sdk))
    with pytest.raises(RuntimeError, match="licences"):
        made.project()._licence_missing()
    terminal = types.SimpleNamespace(isatty=lambda: True)
    monkeypatch.setattr(sys, "stdin", terminal)
    assert made.project()._licence_missing() is True  # Briefcase asks them
    (sdk / "licenses").mkdir()
    (sdk / "licenses" / "android-sdk-license").touch()
    assert made.project()._licence_missing() is False


def test_the_tools_a_build_needs(monkeypatch):
    monkeypatch.setattr(project, "PYTHON_VERSION", (3, 1))
    with pytest.raises(RuntimeError, match="Python 3.1,"):
        project.check_tools()
    monkeypatch.setattr(project, "PYTHON_VERSION", sys.version_info[:2])
    monkeypatch.setattr("importlib.util.find_spec", lambda name: None)
    with pytest.raises(RuntimeError, match=r"patera-mobile\[briefcase\]"):
        project.check_tools()


def test_unknown_systems_and_kinds(field_notes):
    made = field_notes()
    with pytest.raises(ValueError, match="'android' or 'ios'"):
        made.project("windows")
    assert made.project("iOS").system == "ios"
    with pytest.raises(ValueError, match="aab, apk, debug-apk"):
        made.project().package_app("exe")


def test_check_lists_what_is_missing_without_changing_anything(
    field_notes, monkeypatch, tmp_path
):
    made = field_notes(toml="")
    monkeypatch.setattr(check, "_output", lambda *command: (127, ""))
    monkeypatch.delenv("ANDROID_SDK_ROOT", raising=False)
    monkeypatch.setenv("ANDROID_HOME", str(tmp_path / "none"))
    monkeypatch.setenv("BRIEFCASE_HOME", str(tmp_path / "none"))
    results = {result.name: result for result in check.check(made.app, "", made.root)}
    assert not results["mobile.toml"].ok and not results["Android SDK"].ok
    assert "mobile:run android" in str(results["Android SDK"])
    assert "Packages for android" not in results
    assert [path.name for path in made.root.iterdir()] == ["mobile.toml"]
    with pytest.raises(ValueError, match="'android' or 'ios'"):
        check.check(made.app, "symbian", made.root)


# ---- running Briefcase -------------------------------------------------------------


def test_the_app_project_is_made_again_only_when_needed(field_notes, no_packages):
    made = field_notes({"page.py": "A = 1"})
    commands: list[tuple[str, ...]] = []

    def run() -> list[tuple[str, ...]]:
        built = made.project("ios")

        def briefcase(*line: str, ask: bool = False) -> None:
            commands.append(line)
            if line[0] == "create":
                built.bundle.mkdir(parents=True)

        built.briefcase = briefcase  # type: ignore[method-assign]
        commands.clear()
        built.write()
        built.create_or_update()
        return list(commands)

    assert run() == [("create",)]
    (made.project().package_folder / "page.py").write_text("A = 2")
    assert run() == [("update",)]
    (made.root / "mobile.toml").write_text(TOML + 'name = "Other"\n')
    assert run() == [("create",)]
    state = made.project("ios").folder / "state.json"
    state.write_text(json.dumps({**json.loads(state.read_text()), "installed": "x"}))
    assert run() == [("update", "--update-requirements")]
    state.write_text("damaged")
    assert run() == [("create",)]


def test_briefcase_does_not_get_the_project_s_settings(field_notes, monkeypatch):
    calls: list[Any] = []

    def run(line: Any, **options: Any) -> Any:
        calls.append((line, options))
        return types.SimpleNamespace(returncode=3)

    monkeypatch.setattr("subprocess.run", run)
    monkeypatch.setenv("PATERA_SECRET_KEY", "x")
    with pytest.raises(RuntimeError, match="exit code 3"):
        field_notes().project("ios").briefcase("build")
    line, options = calls[0]
    assert line[1:] == ["-m", "briefcase", "build", "iOS", "--no-input"]
    assert "PATERA_SECRET_KEY" not in options["env"] and "PATH" in options["env"]


# ---- requirements ------------------------------------------------------------------


class _Distribution:
    def __init__(self, version: str, requires: Any = (), **files: str) -> None:
        self.version, self.requires, self.files = version, list(requires), files

    def read_text(self, name: str) -> Any:
        return self.files.get(name.split(".")[0])


COMPILED = "Tag: cp313-cp313-macosx_11_0_arm64\n"


@pytest.fixture
def environment(monkeypatch, tmp_path):
    """The packages installed in the project's environment."""
    packages: dict[str, _Distribution] = {
        "patera": _Distribution("1.0", ["pydantic>=2", 'uvloop; extra == "prod"']),
        "patera-mobile": _Distribution("0.1.0", ["patera", "uvicorn"]),
        "uvicorn": _Distribution("0.42", ['httptools; extra == "standard"']),
        "pydantic": _Distribution("2.13", ["pydantic-core==2.99"]),
        "pydantic-core": _Distribution("2.99", WHEEL=COMPILED),
    }

    def distribution(name: str) -> _Distribution:
        if name not in packages:
            raise importlib.metadata.PackageNotFoundError(name)
        return packages[name]

    monkeypatch.setattr("importlib.metadata.distribution", distribution)
    monkeypatch.setattr(requirements, "pypi_has_builds", lambda *args: False)
    monkeypatch.setattr(requirements, "flet_builds", lambda *args: {})
    monkeypatch.setattr(
        requirements,
        "fetch",
        lambda build, system: [_wheel(tmp_path, build.name, build.version)],
    )
    return packages


def _wheel(folder: Path, name: str, version: str, requires: str = "") -> Path:
    """A wheel with nothing but metadata."""
    stem = f"{name.replace('-', '_')}-{version}"
    path = folder / f"{stem}-cp313-cp313-android_24_arm64_v8a.whl"
    with zipfile.ZipFile(path, "w") as archive:
        lines = f"Name: {name}\nVersion: {version}\n"
        archive.writestr(
            f"{stem}.dist-info/METADATA", lines + requires + "\n\nThe description"
        )
    return path


def _project(root: Path, *dependencies: str) -> Path:
    root.mkdir(exist_ok=True)
    (root / "pyproject.toml").write_text(
        f"[project]\nname = 'x'\ndependencies = {json.dumps(dependencies)}\n"
    )
    return root


def test_requirements_of_the_project(tmp_path):
    (tmp_path / "more.txt").write_text("more==1  # why\n")
    (tmp_path / "requirements.txt").write_text(
        "# all\n-r more.txt\n--index-url https://x\n\nnotes>=1 \\\n  --hash=sha256:00\n"
    )
    assert requirements.project_requirements(tmp_path) == ["more==1", "notes>=1"]
    _project(tmp_path, "first")
    assert requirements.project_requirements(tmp_path) == ["first"]


def test_what_only_a_desktop_or_server_needs_is_left_out():
    found = requirements.direct_requirements(
        [
            "patera[auth,desktop,prod]>=1",
            "patera_desktop",
            "uvicorn[standard]",
            "Psutil",
        ]
    )
    assert sorted(map(str, found)) == ["patera-mobile", "patera[auth]>=1", "uvicorn"]
    with pytest.raises(ValueError, match="cannot be used"):
        requirements.direct_requirements(["not a requirement"])


def test_installed_versions_and_tested_builds(environment, tmp_path):
    root = _project(
        tmp_path / "p", "patera", 'colorama; sys_platform == "win32"', "patera-desktop"
    )
    found = requirements.phone_requirements(root, "android")
    assert found.requires == ["patera", "patera-mobile"]
    assert [wheel.name[:20] for wheel in found.wheels] == ["pydantic_core-2.50.4"]
    # pydantic pins the pydantic-core of this computer, so pip chooses it again.
    assert found.constraints == [
        "patera==1.0",
        "patera-mobile==0.1.0",
        "pydantic-core==2.50.4",
        "uvicorn==0.42",
    ]
    assert "2.50.4" in found.notes[0] and "2.99" in found.notes[0]


def test_markers_are_those_of_the_phone(environment):
    environment["patera"].requires += [
        'jni; sys_platform == "android"',
        'objc; platform_system == "iOS"',
        'winreg; os_name == "nt"',
    ]
    environment["jni"] = _Distribution("1")
    environment["objc"] = _Distribution("1")
    direct = requirements.direct_requirements([])
    android = requirements.installed_packages(direct, "android")
    ios = requirements.installed_packages(direct, "ios")
    assert "jni" in android and "objc" not in android
    assert "objc" in ios and "jni" not in ios


def test_a_requirement_that_is_not_installed(environment, tmp_path):
    root = _project(tmp_path / "p", "patera", "absent>=2")
    with pytest.raises(RuntimeError, match="absent .required by the project.*install"):
        requirements.phone_requirements(root, "android")


def test_a_package_without_a_phone_build(environment, tmp_path, monkeypatch):
    environment["fastmath"] = _Distribution("3.1", WHEEL=COMPILED)
    root = _project(tmp_path / "p", "patera", "fastmath>=3")
    with pytest.raises(RuntimeError, match="fastmath 3.1 .*no android build"):
        requirements.phone_requirements(root, "android")
    address = "https://pypi.flet.dev/-/x/fastmath-3.0-cp313.whl#sha256=" + "0" * 64
    monkeypatch.setattr(
        requirements, "flet_builds", lambda *args: {"3.0": [address], "2.0": ["old"]}
    )
    with pytest.raises(RuntimeError) as error:
        requirements.phone_requirements(root, "android")
    assert address in str(error.value) and "old" not in str(error.value)

    wheel = _wheel(root, "fastmath", "3.0")
    found = requirements.phone_requirements(root, "android", (), [wheel.name])
    assert wheel in found.wheels and "fastmath==3.0" in found.constraints
    with pytest.raises(ValueError, match="#sha256="):
        requirements.phone_requirements(
            root, "android", (), [f"https://x.y/{wheel.name}"]
        )


def test_the_c_library_of_android_packages(environment, tmp_path, monkeypatch):
    environment["greenlet"] = _Distribution("3.5.6", WHEEL=COMPILED)
    root = _project(tmp_path / "p", "patera", "greenlet")
    needs = "Requires-Dist: flet-libcpp-shared (>=27)"
    wheel = _wheel(root, "greenlet", "3.5.6", needs)
    monkeypatch.setattr(
        requirements,
        "fetch",
        lambda build, system: (
            [wheel]
            if build.name == "greenlet"
            else [_wheel(tmp_path, build.name, build.version)]
        ),
    )
    found = requirements.phone_requirements(root, "android")
    assert phone_builds.CHAQUOPY_CPP_LIBRARY in found.requires
    assert any(path.name.startswith("flet_libcpp_shared") for path in found.wheels)
    ios = requirements.phone_requirements(root, "ios")
    assert phone_builds.CHAQUOPY_CPP_LIBRARY not in ios.requires


def test_local_packages_are_built_from_their_folders(environment, tmp_path):
    folder = tmp_path / "my package"
    environment["mine"] = _Distribution(
        "1.0",
        ["patera", 'extra-one; extra == "one"'],
        direct_url=json.dumps({"url": folder.as_uri(), "dir_info": {"editable": True}}),
        WHEEL="Tag: py3-none-any\n",
    )
    environment["extra-one"] = _Distribution("5")
    root = _project(tmp_path / "p", "mine[one]")
    found = requirements.phone_requirements(root, "android")
    assert found.local == {"mine": folder}
    assert "extra-one" in found.requires and "extra-one==5" in found.constraints
    assert not [line for line in found.requires if line.startswith("mine")]
    assert "mine==1.0" not in found.constraints


# ---- phone builds --------------------------------------------------------------------


def test_every_tested_build_covers_its_systems():
    for build in phone_builds.PHONE_BUILDS:
        names = [path.rsplit("/", 1)[-1] for path, _ in build.files]
        assert all(len(sha256) == 64 for _, sha256 in build.files)
        assert phone_builds.covers(names, "android"), build.name
        if build.name != phone_builds.CPP_LIBRARY:
            assert phone_builds.covers(names, "ios"), build.name


@pytest.mark.parametrize(
    ("ending", "system", "fits"),
    [
        ("cp313-cp313-android_24_arm64_v8a", "android", True),
        ("cp313-cp313-android_21_x86_64", "android", True),
        ("cp313-cp313-android_30_arm64_v8a", "android", False),
        ("cp313-cp313-ios_13_0_arm64_iphoneos", "ios", True),
        ("cp313-cp313-ios_18_0_arm64_iphoneos", "ios", False),
        ("cp313-cp313-macosx_11_0_arm64", "ios", False),
        ("cp313-cp313-manylinux_2_17_x86_64", "android", False),
        ("py3-none-any", "ios", True),
    ],
)
def test_which_wheels_are_for_a_phone(ending, system, fits):
    assert phone_builds.is_for(f"x-1.0-{ending}.whl", system) is fits


def test_only_the_expected_file_is_used(monkeypatch, tmp_path):
    served = [b"something else"]

    monkeypatch.setattr(
        "urllib.request.urlopen", lambda url, **_: io.BytesIO(served[0])
    )
    expected = hashlib.sha256(b"the wheel").hexdigest()
    url = "https://example.org/x/a%2Bb.whl"
    with pytest.raises(RuntimeError, match="not the file"):
        phone_builds.download(url, expected, tmp_path)
    assert not [path for path in tmp_path.rglob("*") if path.is_file()]
    with pytest.raises(ValueError, match="https"):
        phone_builds.download("http://example.org/a.whl", expected, tmp_path)

    served[0] = b"the wheel"
    path = phone_builds.download(url, expected, tmp_path)
    assert path.name == "a+b.whl" and path.read_bytes() == b"the wheel"
    served[0] = b"not asked again"
    assert phone_builds.download(url, expected, tmp_path) == path
    path.write_bytes(b"damaged")
    served[0] = b"the wheel"
    assert phone_builds.download(url, expected, tmp_path).read_bytes() == b"the wheel"


def test_the_model_has_no_shared_defaults():
    one, two = MobileProject(identifier="a.b"), MobileProject(identifier="a.c")
    one.requirements.append("x")
    assert two.requirements == []
