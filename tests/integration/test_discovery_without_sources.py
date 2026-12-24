"""
Discovery of modules that have no .py file on disk (compiled modules, and
packages inside an archive, as in an Android app), and the warning for an
application without controllers.
"""

from __future__ import annotations

import compileall
import importlib
import itertools
import shutil
import sys
import textwrap
from pathlib import Path
from typing import Any

import pytest

from patera import BaseConfig, Patera, app as app_decorator, on_startup
from patera.controller import Controller, get, path

_names = itertools.count()


def controller(name: str) -> str:
    return textwrap.dedent(f"""
        from patera.controller import Controller, get, path

        @path("/{name.lower()}")
        class {name}(Controller):
            @get("/")
            async def index(self, req):
                return req.res.text(__file__)
    """)


@pytest.fixture
def packaged(tmp_path, monkeypatch):
    """
    Creates an importable package from ``files`` and an application in it.
    ``form`` is "source", "both", "compiled" (only .pyc files) or "zip" (only
    .pyc files, inside an archive).
    """
    applications: list[Patera[Any]] = []
    packages: list[str] = []

    def create(files: dict[str, str], form: str, **config: Any) -> Patera[Any]:
        name = f"patera_packaged_app_{next(_names)}"
        location = tmp_path / f"{name}_{form}"
        root = location / name
        for rel, content in {"__init__.py": "", **files}.items():
            (root / rel).parent.mkdir(parents=True, exist_ok=True)
            (root / rel).write_text(content)
        if form != "source":
            assert compileall.compile_dir(root, quiet=1, legacy=True)
        if form in ("compiled", "zip"):
            for source in root.rglob("*.py"):
                source.unlink()
        if form == "zip":
            archive = shutil.make_archive(str(location), "zip", location)
            shutil.rmtree(location)
            location = Path(archive)
        monkeypatch.syspath_prepend(str(location))
        importlib.import_module(name)
        packages.append(name)
        root = location / name

        settings: dict[str, Any] = {
            "BASE_PATH": str(root),
            "DEFAULT_LOGGER": {"LEVEL": "ERROR", "ENQUEUE": False},
            "LOG_FILES": {
                "ENQUEUE": False,
                "PATH": str(tmp_path / "logs" / f"{name}.jsonl"),
            },
            "STARTUP_BANNER": False,
            **config,
        }
        annotations = {key: Any for key in settings}
        config_cls = type(
            "Config", (BaseConfig,), {"__annotations__": annotations, **settings}
        )
        app_cls = app_decorator(name, configs=config_cls)(type("App", (Patera,), {}))
        application = app_cls()
        applications.append(application)
        return application

    yield create

    for application in applications:
        application._remove_logger_sinks()
    for module in list(sys.modules):
        if module.split(".")[0] in packages:
            del sys.modules[module]


FILES = {
    "api/__init__.py": "",
    "api/users.py": controller("Users"),
    "api/v1/__init__.py": "",
    "api/v1/orders.py": controller("Orders"),
    "api/_private.py": "raise RuntimeError('private module imported')",
    "api/_internal/__init__.py": "raise RuntimeError('private package imported')",
    "api/_internal/secret.py": controller("Secret"),
}


@pytest.mark.parametrize("form", ["source", "both", "compiled", "zip"])
async def test_controllers_are_found_in_every_form(packaged, client_for, form):
    app = packaged(FILES, form)
    controllers = [name for name in app.controllers if name in ("Users", "Orders")]
    assert controllers == ["Users", "Orders"]
    assert "Secret" not in app.controllers
    async with client_for(app) as client:
        for url in ("/users/", "/orders/"):
            module_file = (await client.get(url)).text
            assert module_file.endswith(
                ".pyc" if form in ("compiled", "zip") else ".py"
            )

    report = app._core_loader.format_report()
    assert "  Controllers (api):" in report
    assert "    api/v1/orders.py: Orders" in report


@pytest.mark.parametrize("form", ["compiled", "zip"])
def test_other_component_kinds_are_found_too(packaged, form):
    app = packaged(
        {
            "middleware/tag.py": textwrap.dedent("""
                from patera.middleware import MiddlewareBase, middleware

                @middleware(order=1)
                class Tag(MiddlewareBase):
                    async def middleware(self, req):
                        return await self.next(req)
            """),
            "exceptions/errors.py": textwrap.dedent("""
                from patera.exceptions import ExceptionHandler, exception_handler, handles

                @exception_handler
                class Errors(ExceptionHandler):
                    @handles(KeyError)
                    async def missing(self, req, exc):
                        return req.res.text("missing")
            """),
        },
        form,
    )
    assert "Tag" in {c.__name__ for c in app._middleware_classes.values()}
    assert KeyError in app._exception_handlers


@pytest.mark.parametrize("form", ["compiled", "zip"])
def test_discovery_folder_without_init(packaged, form):
    app = packaged(
        {
            "api/users.py": controller("Users"),
            # Nested, a folder without __init__.py is found by its sources only.
            "api/v1/orders.py": controller("Orders"),
        },
        form,
    )
    assert "Users" in app.controllers
    assert "Orders" not in app.controllers


@pytest.mark.parametrize("form", ["source", "compiled", "zip"])
def test_configured_folders(packaged, form):
    app = packaged(
        {
            "features/__init__.py": "",
            "features/web/__init__.py": "",
            "features/web/users.py": controller("Users"),
        },
        form,
        CONTROLLER_FOLDERS=["features/web", "missing", "features/missing", "../other"],
    )
    assert "Users" in app.controllers
    report = app._core_loader.format_report()
    assert "folder 'features/web' does not exist" not in report
    for folder in ("missing", "features/missing", "../other"):
        assert f"CONTROLLER_FOLDERS: folder {folder!r} does not exist" in report


@pytest.mark.parametrize("form", ["source", "compiled", "zip"])
@pytest.mark.parametrize("broken", ["api/users.py", "api/__init__.py"])
def test_import_errors_in_modules_surface(packaged, form, broken):
    files = {**FILES, broken: "import a_module_that_does_not_exist"}
    with pytest.raises(ModuleNotFoundError, match="a_module_that_does_not_exist"):
        packaged(files, form)


@pytest.mark.parametrize("form", ["source", "compiled"])
def test_modules_named_like_a_discovery_folder_are_not_imported(packaged, form):
    app = packaged(
        {
            "routes.py": "raise RuntimeError('imported')",
            "api/__init__.py": "raise RuntimeError('imported without modules')",
            "public/logo.txt": "",
        },
        form,
    )
    assert "  Controllers: no modules found (api, public)" in (
        app._core_loader.format_report()
    )


# The warning for an application without controllers


@path("/manual")
class Manual(Controller):
    @get("/")
    async def index(self, req):
        return req.res.text("manual")


def warnings(app: Patera[Any]) -> list[str]:
    return [
        record["message"]
        for record in app.log_files.read()
        if record["message"].startswith("No controllers are registered")
    ]


async def test_warning_without_controllers(make_app, client_for):
    app = make_app(
        files={"api/users.py": controller("Users").replace('@path("/users")', "")},
        CONTROLLER_FOLDERS=["web"],
    )
    assert warnings(app) == []  # controllers may still be registered
    async with client_for(app) as client:
        await client.get("/")
        await client.get("/")
        (warning,) = warnings(app)
    assert "api, public, controllers, routers, routes, web" in warning
    assert "Users (no @path)" in warning


async def test_warning_without_lifespan_events(make_app):
    from tests.helpers import make_receive, make_scope

    async def send(message):
        pass

    app = make_app()
    for _ in range(2):
        await app(make_scope(), make_receive(), send)
    assert len(warnings(app)) == 1


async def test_no_warning_with_controllers(make_app, client_for):
    class RegistersAtStartup(Patera):
        @on_startup
        async def register(self):
            self.register_controller(Manual)

    for app in (
        make_app(files={"api/users.py": controller("Users")}),
        make_app(controllers=[Manual]),
        make_app(app_base=RegistersAtStartup),
        make_app(USE_STATIC_PAGES=True),
    ):
        async with client_for(app) as client:
            await client.get("/")
            assert warnings(app) == []


def test_no_warning_in_cli_mode(make_app):
    app = make_app(cli_mode=True)
    app._core_loader.warn_without_controllers()
    assert warnings(app) == []
