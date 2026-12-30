from __future__ import annotations

import asyncio
from typing import Optional

import pytest
from pydantic import BaseModel
from sqlalchemy import Integer, String, select
from sqlalchemy.exc import TimeoutError as PoolTimeoutError
from sqlalchemy.orm import Mapped, mapped_column

from patera import Request, Response
from patera.cli import CLIController, cli_controller, command
from patera.controller import Controller, get, path, post
from patera.ctx import current_request
from patera.database.sql import (
    DeclarativeBaseModel,
    Repository,
    SqlDatabase,
    SqlDatabaseConfig,
    SqlDatabaseManager,
    cli_session,
    query,
    transactional,
)
from patera.database.sql import repository as repository_module
from patera.injectable import Inject

pytestmark = pytest.mark.integration


class Base(DeclarativeBaseModel):
    __abstract__ = True
    __db_name__ = "main"


class Note(Base):
    __tablename__ = "notes"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    title: Mapped[str] = mapped_column(String(100))


class MainDb(SqlDatabase):
    __db_name__ = "main"


class Databases(SqlDatabaseManager):
    databases = [MainDb]


class NoteRepository(Repository[Note]):
    model = Note

    @query("SELECT * FROM notes WHERE title LIKE :pattern ORDER BY id")
    async def search(self, pattern: str) -> list[Note]: ...

    @query("SELECT COUNT(*) AS n FROM notes")
    async def total(self) -> int: ...

    @query("SELECT * FROM notes WHERE id = :note_id")
    async def find(self, note_id: int) -> Optional[Note]: ...

    @query("SELECT id, title FROM notes ORDER BY id")
    async def rows(self) -> list[dict]: ...

    @query("UPDATE notes SET title = :title WHERE id = :note_id")
    async def rename(self, note_id: int, title: str) -> None: ...

    @query("DELETE FROM notes WHERE title LIKE :pattern")
    async def delete_matching(self, pattern: str) -> int: ...

    @query("DELETE FROM notes WHERE id = :note_id")
    async def delete_unannotated(self, note_id: int): ...

    @query("UPDATE notes SET title = title")
    async def touch_rows(self) -> list[dict]: ...


@path("/notes")
class NoteController(Controller):
    notes: Inject[NoteRepository]

    @get("/")
    async def index(self, req: Request) -> Response:
        items = await self.notes.list_all()
        return req.res.json([{"id": n.id, "title": n.title} for n in items])

    @post("/")
    @transactional
    async def create(self, req: Request) -> Response:
        data = await req.json()
        note = await self.notes.create_and_flush(title=data["title"])
        if data.get("fail"):
            raise RuntimeError("rollback please")
        return req.res.json({"id": note.id}).status(201)

    @post("/no-commit")
    async def create_without_transaction(self, req: Request) -> Response:
        await self.notes.create_and_flush(title="discarded")
        return req.res.json({"ok": True})

    @get("/query")
    async def via_model_query(self, req: Request) -> Response:
        page = await Note.query().order_by(Note.id).paginate(page=1, per_page=2)
        first = await Note.query().filter_by(title="b").first()
        return req.res.json(
            {
                "total": page.total,
                "pages": page.pages,
                "has_next": page.has_next,
                "items": [n.title for n in page.items],
                "first_b": first.id if first else None,
                "count": await Note.query().count(),
                "exists": await Note.query().filter(Note.title == "zzz").exists(),
                "sorted": [
                    n.title
                    for n in await Note.query().order_by_strings("title DESC").all()
                ],
            }
        )

    @get("/custom")
    async def custom(self, req: Request) -> Response:
        found = await self.notes.find(1)
        missing = await self.notes.find(999)
        return req.res.json(
            {
                "search": [n.title for n in await self.notes.search("%a%")],
                "total": await self.notes.total(),
                "found": found.title if found else None,
                "missing": missing,
                "rows": await self.notes.rows(),
                "session_is_shared": current_request.session("session")
                is self.notes.session,
            }
        )

    @post("/dml")
    @transactional
    async def dml(self, req: Request) -> Response:
        renamed = await self.notes.rename(1, "renamed")
        deleted = await self.notes.delete_matching("b%")
        unannotated = await self.notes.delete_unannotated(999)
        try:
            await self.notes.touch_rows()
            error = None
        except TypeError as exc:
            error = str(exc)
        return req.res.json(
            {
                "renamed": renamed,
                "deleted": deleted,
                "unannotated": unannotated,
                "error": error,
            }
        )


@pytest.fixture
async def app(make_app, tmp_path, client_for):
    application = make_app(
        controllers=[NoteController],
        extensions=[Databases],
        DEBUG=False,
        MAIN_DB=SqlDatabaseConfig(
            DATABASE_URI=f"sqlite+aiosqlite:///{tmp_path / 'test.db'}"
        ),
    )
    return application


async def _create_schema(app):
    db = app.get_extension(Databases).get_database("main")
    await db.connect()
    async with db.engine.begin() as conn:
        # Only this module's table: all models share one metadata object.
        await conn.run_sync(Base.metadata.create_all, tables=[Note.__table__])


async def test_transactional_requests(app, client_for):
    async with client_for(app) as client:
        await _create_schema(app)
        res = await client.post("/notes/", json={"title": "a"})
        assert res.status_code == 201
        await client.post("/notes/", json={"title": "b"})

        # failure inside a transactional handler rolls back
        res = await client.post("/notes/", json={"title": "c", "fail": True})
        assert res.status_code == 500

        # non transactional requests never commit
        await client.post("/notes/no-commit")

        res = await client.get("/notes/")
        assert [n["title"] for n in res.json()] == ["a", "b"]


async def test_queries_and_repository(app, client_for):
    async with client_for(app) as client:
        await _create_schema(app)
        for title in ("a", "b", "ab"):
            await client.post("/notes/", json={"title": title})

        data = (await client.get("/notes/query")).json()
        assert data == {
            "total": 3,
            "pages": 2,
            "has_next": True,
            "items": ["a", "b"],
            "first_b": 2,
            "count": 3,
            "exists": False,
            "sorted": ["b", "ab", "a"],
        }

        data = (await client.get("/notes/custom")).json()
        assert data["search"] == ["a", "ab"]
        assert data["total"] == 3
        assert data["found"] == "a"
        assert data["missing"] is None
        assert data["rows"][0] == {"id": 1, "title": "a"}
        assert data["session_is_shared"] is True


async def test_query_methods_run_dml_statements(app, client_for):
    async with client_for(app) as client:
        await _create_schema(app)
        for title in ("a", "b1", "b2", "c"):
            await client.post("/notes/", json={"title": title})

        data = (await client.post("/notes/dml")).json()
        assert data["renamed"] is None
        assert data["deleted"] == 2
        assert data["unannotated"] == 0
        assert "-> None, or -> int" in data["error"]

        res = await client.get("/notes/")
        assert [n["title"] for n in res.json()] == ["renamed", "c"]


async def test_order_by_strings_rejects_unknown_columns(app, client_for):
    async with client_for(app):
        await _create_schema(app)
        db = app.get_extension(Databases).get_database("main")
        async with db.create_session() as session:
            with pytest.raises(ValueError):
                Note.query(session).order_by_strings("password")
            with pytest.raises(ValueError):
                Note.query(session).order_by_strings("title sideways")


def test_manager_lookup_and_names(make_app, tmp_path):
    app = make_app(
        extensions=[Databases],
        MAIN_DB={"DATABASE_URI": f"sqlite+aiosqlite:///{tmp_path / 'x.db'}"},
    )
    manager = app.get_extension(Databases)
    db = manager["main"]
    assert manager.get_default_database() is db
    assert db.db_name == "main"
    assert db.nice_name == "main"
    assert app.extensions["main"] is db
    with pytest.raises(KeyError):
        manager.get_database("other")


def test_duplicate_session_names_are_rejected(make_app, tmp_path):
    class SecondDb(SqlDatabase):
        __db_name__ = "second"

    class TwoDatabases(SqlDatabaseManager):
        databases = [MainDb, SecondDb]

    uri = f"sqlite+aiosqlite:///{tmp_path / 'y.db'}"
    with pytest.raises(RuntimeError, match="DATABASE_SESSION_NAME"):
        make_app(
            extensions=[TwoDatabases],
            MAIN_DB=SqlDatabaseConfig(DATABASE_URI=uri),
            SECOND_DB=SqlDatabaseConfig(DATABASE_URI=uri),
        )

    app = make_app(
        extensions=[TwoDatabases],
        MAIN_DB=SqlDatabaseConfig(DATABASE_URI=uri),
        SECOND_DB=SqlDatabaseConfig(
            DATABASE_URI=uri, DATABASE_SESSION_NAME="second_session"
        ),
    )
    assert len(app.get_extension(TwoDatabases).databases_list) == 2


def test_db_name_defaults_to_class_name(make_app, tmp_path):
    class AnalyticsDb(SqlDatabase):
        pass

    app = make_app(ANALYTICS_DB=SqlDatabaseConfig(DATABASE_URI="sqlite+aiosqlite://"))
    assert AnalyticsDb(app).db_name == "analyticsdb"


@cli_controller(name="seed")
class SeedCLI(CLIController):
    @command("run")
    @cli_session("main")
    async def run(self, title: str) -> int:
        note = Note(title=title)
        current_request.session("session").add(note)
        await current_request.session("session").flush()
        return note.id


async def test_cli_session(make_app, tmp_path):
    uri = f"sqlite+aiosqlite:///{tmp_path / 'cli.db'}"
    app = make_app(
        cli_mode=True,
        extensions=[Databases],
        MAIN_DB=SqlDatabaseConfig(DATABASE_URI=uri),
    )
    await _create_schema(app)
    await app.get_extension(Databases).get_database("main").disconnect()
    cli = SeedCLI(app)
    assert await cli.run("from cli") == 1

    db = app.get_extension(Databases).get_database("main")
    await db.connect()
    rows = await db.execute_raw(select(Note.title))
    assert [r["title"] for r in rows] == ["from cli"]
    assert await db.count_tables() == 1
    per_table, total = await db.count_rows_exact()
    assert per_table == {"notes": 1} and total == 1
    overview = await db.collect_db_overview()
    assert overview
    await db.disconnect()


class _FakeSession:
    """Stands in for another database's session opened inside a scope."""

    closed = False

    async def close(self) -> None:
        self.closed = True


@path("/scoped")
class ScopedController(Controller):
    @get("/")
    async def index(self, req: Request) -> Response:
        from patera.ctx import get_request_context

        req.set_user("ana")
        db = self.app.get_extension(Databases).get_database("main")
        request_session = Note.get_session()
        other = _FakeSession()
        async with db.session_scope() as session:
            inside = {
                "user": current_request.user,
                "same_request": current_request.request is req,
                "scope_session_bound": Note.get_session() is session,
            }
            session.add(Note(title="from scope"))
            get_request_context().sessions.set_session("other", other)  # type: ignore[union-attr, arg-type]
        return req.res.json(
            {
                **inside,
                "request_session_kept": Note.get_session() is request_session,
                "other_closed": other.closed,
                "other_not_in_request": current_request.session("other") is None,
            }
        )


async def test_session_scope_inside_a_request(make_app, tmp_path, client_for):
    app = make_app(
        controllers=[ScopedController],
        extensions=[Databases],
        DEBUG=False,
        MAIN_DB=SqlDatabaseConfig(
            DATABASE_URI=f"sqlite+aiosqlite:///{tmp_path / 'scoped.db'}"
        ),
    )
    async with client_for(app) as client:
        await _create_schema(app)
        res = await client.get("/scoped/")
    assert res.json() == {
        "user": "ana",
        "same_request": True,
        "scope_session_bound": True,
        "request_session_kept": True,
        "other_closed": True,
        "other_not_in_request": True,
    }
    db = app.get_extension(Databases).get_database("main")
    try:
        async with db.session_scope() as session:
            titles = (await session.execute(select(Note.title))).scalars().all()
    finally:
        await db.disconnect()
    assert titles == ["from scope"]  # committed by the scope, not the request


# ----- Response[Model] bodies made of ORM objects ------------------------------


class NoteOut(BaseModel):
    id: int
    title: str


@path("/typed")
class TypedNoteController(Controller):
    notes: Inject[NoteRepository]

    @get("/")
    async def index(self, req: Request) -> Response[list[NoteOut]]:
        # Not transactional: the request's session is rolled back and closed
        # before the response is sent, which expires these objects.
        return req.res.json(await self.notes.list_all())

    @post("/")
    @transactional
    async def create(self, req: Request) -> Response[NoteOut]:
        return req.res.json(await self.notes.create_and_flush(title="typed"))

    @post("/mismatch")
    @transactional
    async def mismatch(self, req: Request) -> Response[NoteOut]:
        await self.notes.create_and_flush(title="never committed")
        return req.res.json({"id": "not a number", "title": "x"})


@pytest.mark.parametrize("expire_on_commit", [False, True])
async def test_orm_objects_in_typed_responses_are_read_before_sessions_close(
    make_app, tmp_path, client_for, expire_on_commit
):
    app = make_app(
        controllers=[TypedNoteController],
        extensions=[Databases],
        DEBUG=False,
        MAIN_DB=SqlDatabaseConfig(
            DATABASE_URI=f"sqlite+aiosqlite:///{tmp_path / 'typed.db'}",
            EXPIRE_ON_COMMIT=expire_on_commit,
        ),
    )
    async with client_for(app) as client:
        await _create_schema(app)
        res = await client.post("/typed/")
        assert res.status_code == 200, res.text
        assert res.json() == {"id": 1, "title": "typed"}

        res = await client.get("/typed/")
        assert res.status_code == 200, res.text
        assert res.json() == [{"id": 1, "title": "typed"}]

        # A body that does not fit its type fails before the commit.
        res = await client.post("/typed/mismatch")
        assert res.status_code == 500
        res = await client.get("/typed/")
        assert [note["title"] for note in res.json()] == ["typed"]


# ----- SQLite foreign keys ---------------------------------------------------------


@pytest.mark.parametrize("enforced", [False, True])
async def test_sqlite_foreign_keys_setting(make_app, tmp_path, enforced):
    app = make_app(
        extensions=[Databases],
        MAIN_DB=SqlDatabaseConfig(
            DATABASE_URI=f"sqlite+aiosqlite:///{tmp_path / 'fk.db'}",
            SQLITE_FOREIGN_KEYS=enforced,
        ),
    )
    db = app.get_extension(Databases).get_database("main")
    await db.connect()
    try:
        async with db.engine.begin() as conn:
            assert (await conn.exec_driver_sql("PRAGMA foreign_keys")).scalar() == int(
                enforced
            )
            await conn.exec_driver_sql("CREATE TABLE parents (id INTEGER PRIMARY KEY)")
            await conn.exec_driver_sql(
                "CREATE TABLE children (id INTEGER PRIMARY KEY, parent_id INTEGER "
                "REFERENCES parents(id) ON DELETE CASCADE)"
            )
            await conn.exec_driver_sql("INSERT INTO parents (id) VALUES (1)")
            await conn.exec_driver_sql("INSERT INTO children (parent_id) VALUES (1)")
            await conn.exec_driver_sql("DELETE FROM parents WHERE id = 1")
            left = (
                await conn.exec_driver_sql("SELECT COUNT(*) FROM children")
            ).scalar()
        assert left == (0 if enforced else 1)

        # A new engine after a reconnect gets the hook again.
        await db.disconnect()
        await db.connect()
        async with db.engine.connect() as conn:
            assert (await conn.exec_driver_sql("PRAGMA foreign_keys")).scalar() == int(
                enforced
            )
    finally:
        await db.disconnect()


# ----- SQLite busy timeout ---------------------------------------------------------


@pytest.mark.parametrize(
    ("query", "setting", "expected"),
    [
        ("", None, 5000),  # the driver's default
        ("?timeout=10", None, 10000),  # the URI alone
        ("", 12.5, 12500),
        ("?timeout=10", 0.25, 250),  # the setting wins over the URI
        ("", 0, 0),
    ],
)
async def test_sqlite_busy_timeout_setting(
    make_app, tmp_path, query, setting, expected
):
    app = make_app(
        extensions=[Databases],
        MAIN_DB=SqlDatabaseConfig(
            DATABASE_URI=f"sqlite+aiosqlite:///{tmp_path / 'busy.db'}{query}",
            SQLITE_BUSY_TIMEOUT=setting,
        ),
    )
    db = app.get_extension(Databases).get_database("main")
    await db.connect()
    try:
        async with db.engine.connect() as conn:
            timeout = (await conn.exec_driver_sql("PRAGMA busy_timeout")).scalar()
            foreign_keys = (await conn.exec_driver_sql("PRAGMA foreign_keys")).scalar()
        assert (timeout, foreign_keys) == (expected, 0)
    finally:
        await db.disconnect()


async def test_sqlite_settings_together_and_validation(make_app, tmp_path):
    app = make_app(
        extensions=[Databases],
        MAIN_DB=SqlDatabaseConfig(
            DATABASE_URI=f"sqlite+aiosqlite:///{tmp_path / 'both.db'}",
            SQLITE_FOREIGN_KEYS=True,
            SQLITE_BUSY_TIMEOUT=2,
        ),
    )
    db = app.get_extension(Databases).get_database("main")
    await db.connect()
    try:
        async with db.engine.connect() as conn:
            assert (await conn.exec_driver_sql("PRAGMA foreign_keys")).scalar() == 1
            assert (await conn.exec_driver_sql("PRAGMA busy_timeout")).scalar() == 2000
    finally:
        await db.disconnect()

    with pytest.raises(ValueError):
        SqlDatabaseConfig(DATABASE_URI="sqlite+aiosqlite://", SQLITE_BUSY_TIMEOUT=-1)


# ----- Connection pool -------------------------------------------------------------


def _database(make_app, uri, **settings):
    app = make_app(
        extensions=[Databases], MAIN_DB=SqlDatabaseConfig(DATABASE_URI=uri, **settings)
    )
    return app.get_extension(Databases).get_database("main")


@pytest.mark.parametrize(
    ("settings", "expected"),
    [
        ({}, (5, 10, 30, 1800)),
        (
            {
                "POOL_SIZE": 2,
                "POOL_MAX_OVERFLOW": 0,
                "POOL_TIMEOUT": 0.5,
                "POOL_RECYCLE": 60,
            },
            (2, 0, 0.5, 60),
        ),
        ({"POOL_RECYCLE": None}, (5, 10, 30, -1)),
    ],
)
@pytest.mark.parametrize(
    "uri", ["sqlite+aiosqlite:///{}", "postgresql+asyncpg://user:pass@127.0.0.1:1/app"]
)
async def test_pool_settings_reach_the_pool(
    make_app, tmp_path, uri, settings, expected
):
    db = _database(make_app, uri.format(tmp_path / "pool.db"), **settings)
    await db.connect()  # creates the engine; connections are opened on first use
    try:
        pool = db.engine.pool
        found = (pool.size(), pool._max_overflow, pool.timeout(), pool._recycle)
        assert found == expected
        assert pool._pre_ping is True
    finally:
        await db.disconnect()


async def test_pool_settings_limit_the_open_connections(make_app, tmp_path):
    db = _database(
        make_app,
        f"sqlite+aiosqlite:///{tmp_path / 'limit.db'}",
        POOL_SIZE=1,
        POOL_MAX_OVERFLOW=1,
        POOL_TIMEOUT=0.05,
    )
    await db.connect()
    try:
        async with db.engine.connect(), db.engine.connect():
            with pytest.raises(PoolTimeoutError):
                async with db.engine.connect():
                    pass
        assert db.engine.pool.checkedin() == 1  # the overflow one was closed
        async with db.engine.connect() as conn:
            assert (await conn.exec_driver_sql("SELECT 1")).scalar() == 1
    finally:
        await db.disconnect()


@pytest.mark.parametrize("uri", ["sqlite+aiosqlite://", "sqlite+aiosqlite:///:memory:"])
async def test_in_memory_sqlite_ignores_the_pool_size(make_app, uri):
    db = _database(
        make_app, uri, POOL_SIZE=3, POOL_MAX_OVERFLOW=0, POOL_TIMEOUT=1, POOL_RECYCLE=60
    )
    await db.connect()
    try:
        async with db.engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all, tables=[Note.__table__])
        assert await db.count_tables() == 1  # still the same database
    finally:
        await db.disconnect()


@pytest.mark.parametrize(
    "setting",
    [
        {"POOL_SIZE": 0},
        {"POOL_MAX_OVERFLOW": -1},
        {"POOL_TIMEOUT": -1},
        {"POOL_RECYCLE": 0},
    ],
)
def test_pool_settings_are_validated(setting):
    with pytest.raises(ValueError, match=next(iter(setting))):
        SqlDatabaseConfig(DATABASE_URI="sqlite+aiosqlite://", **setting)


# ----- @query plans ----------------------------------------------------------------


class PlanRepository(Repository[Note]):
    model = Note

    @query("SELECT * FROM notes WHERE id >= :low AND title LIKE :pattern ORDER BY id")
    async def pick(self, low: int, pattern: str = "%") -> list[Note]: ...

    @query("SELECT id, title FROM notes WHERE id = :note_id")
    async def card(self, note_id: int) -> Optional[NoteCard]: ...


class NoteCard(BaseModel):  # defined after the repository that names it
    id: int
    title: str


@pytest.fixture
async def plans(make_app, tmp_path):
    app = make_app(
        extensions=[Databases],
        MAIN_DB=SqlDatabaseConfig(
            DATABASE_URI=f"sqlite+aiosqlite:///{tmp_path / 'plans.db'}"
        ),
    )
    await _create_schema(app)
    db = app.get_extension(Databases).get_database("main")
    async with db.session_scope() as session:
        session.add_all([Note(title=title) for title in ("a", "b", "ab")])
    yield db, PlanRepository(app)
    await db.disconnect()


async def test_query_methods_are_inspected_once(plans, monkeypatch):
    db, notes = plans
    inspected: list[str] = []
    for name in ("signature", "get_type_hints", "text"):
        original = getattr(repository_module, name)

        def counted(value, _original=original, _name=name):
            inspected.append(_name)
            return _original(value)

        monkeypatch.setattr(repository_module, name, counted)
    # The class is shared by the tests of this module: start without a plan.
    method = PlanRepository.pick.__wrapped__
    monkeypatch.delattr(method, "__query_plan__", raising=False)

    async with db.session_scope():
        for _ in range(3):
            assert [n.title for n in await notes.pick(2)] == ["b", "ab"]
    assert sorted(inspected) == ["get_type_hints", "signature", "text"]


async def test_query_calls_do_not_share_arguments(plans):
    db, notes = plans

    async def titles(*args, **kwargs):
        async with db.session_scope():
            return [n.title for n in await notes.pick(*args, **kwargs)]

    assert await titles(1, "a%") == ["a", "ab"]
    assert await titles(2) == ["b", "ab"]  # the default, not the last pattern
    assert await titles(pattern="b", low=1) == ["b"]
    assert await asyncio.gather(titles(1), titles(3), titles(1, "b")) == [
        ["a", "b", "ab"],
        ["ab"],
        ["b"],
    ]
    with pytest.raises(TypeError):
        await titles(1, "a", "too many")


async def test_query_annotations_may_name_later_classes(plans):
    db, notes = plans
    async with db.session_scope():
        for _ in range(2):
            assert await notes.card(1) == NoteCard(id=1, title="a")
            assert await notes.card(99) is None


async def test_a_failed_inspection_is_not_remembered(plans, monkeypatch):
    db, notes = plans
    monkeypatch.delattr(
        PlanRepository.card.__wrapped__, "__query_plan__", raising=False
    )
    async with db.session_scope():
        with monkeypatch.context() as missing:
            missing.delitem(globals(), "NoteCard")
            with pytest.raises(NameError):
                await notes.card(1)
        assert await notes.card(1) == NoteCard(id=1, title="a")
