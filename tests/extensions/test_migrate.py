from __future__ import annotations

import os
import uuid
from urllib.parse import quote

import pytest

from patera import BaseConfig
from patera.database.sql import SqlDatabase, SqlDatabaseConfig
from patera.migrate import Migrate


class MigratedDb(SqlDatabase, Migrate):
    __db_name__ = "main"


@pytest.fixture
def migrate(make_app, tmp_path):
    app = make_app(
        cli_mode=True,
        MIGRATED_DB=SqlDatabaseConfig(
            DATABASE_URI="postgresql+asyncpg://user:p%40ss@db.example:5433/app",
            MIGRATE_DATABASE_MIGRATION_DIR="db/migrations",
        ),
    )
    db = MigratedDb(app)
    return app, db._migrate


def test_cli_controller_registered(migrate):
    app, _ = migrate
    assert "migrate" in app._cli_controllers


@pytest.mark.parametrize(
    ("uri", "expected"),
    [
        ("sqlite+aiosqlite:///./app.db", {"type": "sqlite", "database": "./app.db"}),
        (
            "sqlite:////var/data/app.db",
            {"type": "sqlite", "database": "/var/data/app.db"},
        ),
        (
            "postgresql+asyncpg://user:pw@host:5432/name",
            {
                "type": "postgresql",
                "username": "user",
                "password": "pw",
                "host": "host",
                "port": "5432",
                "database": "name",
            },
        ),
    ],
)
def test_parse_database_uri(migrate, uri, expected):
    _, mig = migrate
    parsed = mig.parse_database_uri(uri)
    for key, value in expected.items():
        assert parsed[key] == value


def _captured_settings(app, monkeypatch) -> dict:
    captured: dict = {}

    class FakeConfigFile:
        def __init__(self, **kwargs):
            captured.update(kwargs)

    from patera.migrate import migrate as migrate_module

    monkeypatch.setattr(migrate_module, "PywayConfigFile", FakeConfigFile)
    ctrl = app._cli_controllers["migrate"]
    ctrl._get_configs_from_file()
    ctrl._clear_env_vars()
    return captured


def test_pyway_config_file_holds_no_credentials(migrate):
    _, mig = migrate
    assert mig._migrations_path.is_dir()
    mig.create_pyway_config()
    text = mig._configs_path.read_text()
    assert "database_migration_dir: db/migrations" in text
    assert "database_table: pyway_migrations" in text
    for secret in (
        "p@ss",
        "p%40ss",
        "database_username",
        "db.example",
        "database_password",
    ):
        assert secret not in text


def test_connection_comes_from_the_database_uri(migrate, monkeypatch):
    app, mig = migrate
    mig.create_pyway_config()
    captured = _captured_settings(app, monkeypatch)
    assert captured["database_type"] == "postgres"  # Pyway's name
    assert captured["database_username"] == "user"
    assert captured["database_password"] == "p@ss"  # decoded
    assert captured["database_host"] == "db.example"
    assert captured["database_port"] == "5433"
    assert captured["database_name"] == "app"


def test_config_file_values_override_and_are_optional(migrate, monkeypatch):
    app, mig = migrate
    # Without a config file the commands still have everything they need.
    assert _captured_settings(app, monkeypatch)["database_name"] == "app"

    mig.create_pyway_config()
    text = mig._configs_path.read_text()
    # A blank line, a comment and a value containing ": " are tolerated.
    mig._configs_path.write_text(
        text + "\n# comment\ndatabase_host: replica: 1\ndatabase_table: history\n"
    )
    captured = _captured_settings(app, monkeypatch)
    assert captured["database_host"] == "replica: 1"
    assert captured["database_table"] == "history"
    assert captured["database_password"] == "p@ss"


def test_percent_encoded_credentials_are_decoded(migrate):
    _, mig = migrate
    parsed = mig.parse_database_uri(
        "postgresql+asyncpg://us%3Aer:p%40ss%2Fw%25rd@host:5432/my%20db"
    )
    assert parsed["username"] == "us:er"
    assert parsed["password"] == "p@ss/w%rd"
    assert parsed["database"] == "my db"


class ReportsDb(SqlDatabase, Migrate):
    __db_name__ = "reports"


def test_two_migrating_databases_keep_their_own_names(make_app):
    app = make_app(
        cli_mode=True,
        MIGRATED_DB=SqlDatabaseConfig(
            DATABASE_URI="sqlite+aiosqlite:///./main.db",
            MIGRATE_CLI_NAME="migrate-main",
        ),
        REPORTS_DB=SqlDatabaseConfig(
            DATABASE_URI="sqlite+aiosqlite:///./reports.db",
            MIGRATE_CLI_NAME="migrate-reports",
            MIGRATE_DATABASE_MIGRATION_DIR="reports_migrations",
        ),
    )
    main = MigratedDb(app)._migrate
    reports = ReportsDb(app)._migrate
    controllers = app._cli_controllers
    assert controllers["migrate-main"] is main._cli_controller
    assert controllers["migrate-reports"] is reports._cli_controller
    # The names stay attached to their own controllers.
    assert main._cli_controller.ctrl_name == "migrate-main"
    assert reports._cli_controller.ctrl_name == "migrate-reports"
    assert main._cli_controller._ext is main
    assert reports._cli_controller._ext is reports
    names = [c.name for c in app.cli_commands()]
    assert "migrate-main:migrate" in names and "migrate-reports:migrate" in names


def test_two_databases_with_the_same_migration_name_conflict(make_app):
    app = make_app(
        cli_mode=True,
        MIGRATED_DB=SqlDatabaseConfig(DATABASE_URI="sqlite+aiosqlite:///./main.db"),
        REPORTS_DB=SqlDatabaseConfig(
            DATABASE_URI="sqlite+aiosqlite:///./reports.db",
            MIGRATE_DATABASE_MIGRATION_DIR="reports_migrations",
        ),
    )
    MigratedDb(app)
    with pytest.raises(ValueError, match="Set a different MIGRATE_CLI_NAME"):
        ReportsDb(app)


def _sqlite_app(make_app, tmp_path, **settings):
    database = tmp_path / "app.db"
    app = make_app(
        cli_mode=True,
        MIGRATED_DB=SqlDatabaseConfig(
            DATABASE_URI=f"sqlite+aiosqlite:///{database}", **settings
        ),
    )
    db = MigratedDb(app)
    return db._migrate, database


def _tables(database) -> set[str]:
    import sqlite3
    from contextlib import closing

    with closing(sqlite3.connect(database)) as conn:
        rows = conn.execute("SELECT name FROM sqlite_master WHERE type='table'")
        return {name for (name,) in rows}


async def test_migrations_run_with_the_default_names(make_app, tmp_path, capsys):
    mig, database = _sqlite_app(make_app, tmp_path)
    (mig._migrations_path / "V1_0__notes.sql").write_text(
        "CREATE TABLE notes (id INTEGER PRIMARY KEY);"
    )
    (mig._migrations_path / "README.md").write_text("Not a migration.")
    await mig._cli_controller.migrate()
    assert "notes" in _tables(database)
    assert "V1_0__notes.sql SUCCESS" in capsys.readouterr().out


async def test_migration_naming_settings(make_app, tmp_path, capsys):
    mig, database = _sqlite_app(
        make_app,
        tmp_path,
        MIGRATE_SQL_MIGRATION_PREFIX="R",
        MIGRATE_SQL_MIGRATION_SEPARATOR="--",
        MIGRATE_SQL_MIGRATION_SUFFIXES=".up.sql, .ddl",
    )
    (mig._migrations_path / "R1_0--notes.up.sql").write_text(
        "CREATE TABLE notes (id INTEGER PRIMARY KEY);"
    )
    (mig._migrations_path / "R1_1--tags.ddl").write_text(
        "CREATE TABLE tags (id INTEGER PRIMARY KEY);"
    )
    (mig._migrations_path / "notes.txt").write_text("ignored")
    await mig._cli_controller.migrate()
    assert {"notes", "tags"} <= _tables(database)
    output = capsys.readouterr().out
    assert "R1_0--notes.up.sql SUCCESS" in output
    assert "R1_1--tags.ddl SUCCESS" in output

    # A file with a migration ending but another naming is an error,
    # never silently skipped.
    (mig._migrations_path / "R1_2__wrong.up.sql").write_text("SELECT 1;")
    with pytest.raises(ValueError, match="does not match the configured naming"):
        await mig._cli_controller.migrate()


async def test_pyway_names_are_restored_after_a_command(make_app, tmp_path):
    from pyway import settings
    from pyway.helpers import Utils

    mig, _ = _sqlite_app(make_app, tmp_path, MIGRATE_SQL_MIGRATION_PREFIX="R")
    original = Utils.__dict__["get_version_from_name"]
    await mig._cli_controller.info()
    assert settings.SQL_MIGRATION_PREFIX == "V"
    assert Utils.__dict__["get_version_from_name"] is original
    assert Utils.get_version_from_name("V2_1__x.sql") == "2.1"


# ---- Status API ---------------------------------------------------------------


def _sqlite_db(make_app, tmp_path, **settings):
    database = tmp_path / "app.db"
    app = make_app(
        cli_mode=True,
        MIGRATED_DB=SqlDatabaseConfig(
            DATABASE_URI=f"sqlite+aiosqlite:///{database}", **settings
        ),
    )
    return MigratedDb(app)


async def test_status_compares_scripts_with_the_history(make_app, tmp_path):
    from patera.migrate import MigrationState

    db = _sqlite_db(make_app, tmp_path)
    mig = db.migrations
    assert mig is db._migrate
    folder = mig.migrations_path
    (folder / "V1_0__create_notes.sql").write_text(
        "CREATE TABLE notes (id INTEGER PRIMARY KEY);"
    )
    (folder / "V1_1__add_tags.sql").write_text(
        "CREATE TABLE tags (id INTEGER PRIMARY KEY);"
    )
    (folder / "V1_2__drop_x.sql").write_text(
        "CREATE TABLE gone (id INTEGER PRIMARY KEY);"
    )
    (folder / "README.md").write_text("not a migration")
    await db.connect()
    try:
        before = await mig.status()
        assert not before.history_table_exists
        assert before.current_version is None
        assert [m.state for m in before.migrations] == [MigrationState.PENDING] * 3

        await mig._cli_controller.migrate()
        # Afterwards: one file edited, one deleted, one new, one misnamed.
        (folder / "V1_1__add_tags.sql").write_text("-- edited")
        (folder / "V1_2__drop_x.sql").unlink()
        (folder / "V2_0__more.sql").write_text("SELECT 1;")
        (folder / "notes.sql").write_text("SELECT 1;")

        status = await mig.status()
    finally:
        await db.disconnect()

    assert status.history_table_exists
    states = {m.name: m.state for m in status.migrations}
    assert states == {
        "V1_0__create_notes.sql": MigrationState.APPLIED,
        "V1_1__add_tags.sql": MigrationState.CHECKSUM_MISMATCH,
        "V1_2__drop_x.sql": MigrationState.MISSING_FILE,
        "V2_0__more.sql": MigrationState.PENDING,
        "notes.sql": MigrationState.INVALID_NAME,
    }
    assert [m.name for m in status.migrations][-1] == "notes.sql"
    first = status.migrations[0]
    assert (first.version, first.description) == ("01.00", "create notes")
    assert first.applied_at is not None and first.checksum == first.applied_checksum
    assert status.current_version == "01.02"
    assert [m.name for m in status.pending] == ["V2_0__more.sql"]
    assert {m.name for m in status.problems} == {
        "V1_1__add_tags.sql",
        "V1_2__drop_x.sql",
        "notes.sql",
    }


async def test_status_with_custom_naming(make_app, tmp_path):
    from patera.migrate import MigrationState

    db = _sqlite_db(
        make_app,
        tmp_path,
        MIGRATE_SQL_MIGRATION_PREFIX="R",
        MIGRATE_SQL_MIGRATION_SEPARATOR="--",
        MIGRATE_SQL_MIGRATION_SUFFIXES=".up.sql, .ddl",
    )
    (db.migrations.migrations_path / "R1_0--notes_table.up.sql").write_text("SELECT 1;")
    await db.connect()
    try:
        status = await db.migrations.status()
    finally:
        await db.disconnect()
    (only,) = status.migrations
    assert only.state is MigrationState.PENDING
    assert (only.version, only.description) == ("01.00", "notes table")


def test_script_reads_only_listed_scripts(make_app, tmp_path):
    db = _sqlite_db(make_app, tmp_path)
    folder = db.migrations.migrations_path
    (folder / "V1_0__notes.sql").write_text("CREATE TABLE notes (id INTEGER);")
    (folder / "README.md").write_text("secret")
    assert db.migrations.script_names() == ["V1_0__notes.sql"]
    assert db.migrations.script("V1_0__notes.sql").startswith("CREATE TABLE")
    for name in ("README.md", "../app.db", ".pyway.conf", "missing.sql"):
        with pytest.raises(KeyError):
            db.migrations.script(name)


def test_database_without_migrate_has_no_migrations(make_app):
    class PlainDb(SqlDatabase):
        __db_name__ = "plain"

    app = make_app(
        cli_mode=True,
        PLAIN_DB=SqlDatabaseConfig(DATABASE_URI="sqlite+aiosqlite:///./plain.db"),
    )
    assert PlainDb(app).migrations is None


# ---- PostgreSQL ----------------------------------------------------------------


def test_older_config_file_with_the_sqlalchemy_type(migrate, monkeypatch):
    app, mig = migrate
    mig._configs_path.write_text("database_type: postgresql\n")
    assert _captured_settings(app, monkeypatch)["database_type"] == "postgres"


def test_postgres_values_are_quoted_when_needed(make_app, monkeypatch):
    app = make_app(
        cli_mode=True,
        MIGRATED_DB=SqlDatabaseConfig(
            DATABASE_URI="postgresql+asyncpg://user:a%20b%5Cc%27d@db.example/my%20db"
        ),
    )
    mig = MigratedDb(app)._migrate
    captured = _captured_settings(app, monkeypatch)
    assert captured["database_username"] == "user"
    assert captured["database_password"] == r"'a b\\c\'d'"
    assert captured["database_name"] == "'my db'"

    # Values of the config file are passed to Pyway as they are written.
    mig._configs_path.write_text("database_password: 'x y'\n")
    assert _captured_settings(app, monkeypatch)["database_password"] == "'x y'"


@pytest.mark.skipif(
    not os.environ.get("PATERA_TEST_PG_URI"), reason="needs PATERA_TEST_PG_URI"
)
@pytest.mark.parametrize(
    "password", ["p@ss/w%rd", "with space", "back\\slash", "quo'te"]
)
async def test_postgres_migrations(make_app, password):
    from sqlalchemy import text
    from sqlalchemy.engine import make_url
    from sqlalchemy.ext.asyncio import create_async_engine

    url = make_url(os.environ["PATERA_TEST_PG_URI"])
    name = f"patera_test_{uuid.uuid4().hex[:12]}"
    escaped = password.replace("'", "''")
    engine = create_async_engine(url, isolation_level="AUTOCOMMIT")
    async with engine.connect() as conn:
        await conn.exec_driver_sql(f"CREATE ROLE {name} LOGIN PASSWORD '{escaped}'")
        # The role must be able to give the database to the new owner.
        await conn.exec_driver_sql(f"GRANT {name} TO CURRENT_USER")
        await conn.exec_driver_sql(f"CREATE DATABASE {name} OWNER {name}")
    try:
        address = f"{url.host}:{url.port or 5432}"
        app = make_app(
            cli_mode=True,
            MIGRATED_DB=SqlDatabaseConfig(
                DATABASE_URI=(
                    f"postgresql+asyncpg://{name}:{quote(password, safe='')}"
                    f"@{address}/{name}"
                )
            ),
        )
        db = MigratedDb(app)
        script = db.migrations.migrations_path / "V1_0__notes.sql"
        script.write_text("CREATE TABLE notes (id SERIAL PRIMARY KEY);")
        await db.migrations._cli_controller.migrate()
        await db.connect()
        assert await db.execute_raw(text("SELECT count(*) AS n FROM notes"))
        assert not (await db.migrations.status()).pending
        await db.disconnect()
    finally:
        async with engine.connect() as conn:
            await conn.exec_driver_sql(f"DROP DATABASE {name} WITH (FORCE)")
            await conn.exec_driver_sql(f"DROP ROLE {name}")
        await engine.dispose()


# ---- Checksums and environment variables -----------------------------------------


@pytest.mark.parametrize("script", ["V1_0__notes.sql", "V01_01__notes.sql"])
async def test_checksum_accepts_an_edited_migration(make_app, tmp_path, script):
    mig, _ = _sqlite_app(make_app, tmp_path)
    file = mig._migrations_path / script
    file.write_text("CREATE TABLE notes (id INTEGER PRIMARY KEY);")
    controller = mig._cli_controller
    await controller.migrate()

    file.write_text("CREATE TABLE notes (id INTEGER PRIMARY KEY); -- edited")
    with pytest.raises(BaseException):
        await controller.validate()
    await controller.checksum(script)
    await controller.validate()


def test_settings_in_lower_case_from_the_environment(make_app, tmp_path):
    mig, _ = _sqlite_app(
        make_app,
        tmp_path,
        MIGRATE_SQL_MIGRATION_PREFIX="A",
        migrate_sql_migration_prefix="R",
        migrate_table="history",
    )
    assert mig.naming.prefix == "R"
    assert mig.pyway_settings()["database_table"] == "history"


def test_settings_from_single_environment_variables(make_app, tmp_path, monkeypatch):
    uri = f"sqlite+aiosqlite:///{tmp_path / 'app.db'}"
    monkeypatch.setenv("PATERA_MIGRATED_DB__DATABASE_URI", uri)
    monkeypatch.setenv("PATERA_MIGRATED_DB__MIGRATE_TABLE", "history")
    monkeypatch.setenv("PATERA_MIGRATED_DB__MIGRATE_CLI_NAME", "main-db")

    class DbSettings(BaseConfig):
        BASE_PATH: str = "."
        MIGRATED_DB: SqlDatabaseConfig

    app = make_app(cli_mode=True, MIGRATED_DB=DbSettings().MIGRATED_DB)
    mig = MigratedDb(app)._migrate
    assert mig.pyway_settings()["database_table"] == "history"
    assert "main-db" in app._cli_controllers
