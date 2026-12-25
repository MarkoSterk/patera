"""
JSON values and database constraints in the Admin record forms.

Runs on SQLite and, with PATERA_TEST_PG_URI, PostgreSQL.
"""

from __future__ import annotations

import os
from typing import Any, Optional

import pytest
from sqlalchemy import JSON, CheckConstraint, ForeignKey, Integer, String, text
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.orm import Mapped, mapped_column

from patera import HttpStatus
from patera.admin import AdminInterface
from patera.admin.form_values import AdminFormError, form_values
from patera.auth import AuthConfig
from patera.database.sql import (
    DeclarativeBaseModel,
    SqlDatabase,
    SqlDatabaseConfig,
    SqlDatabaseManager,
)
from patera.database.sql.declarative_base import ModelMeta

from tests.extensions.test_admin import ADMIN, ADMIN_CONFIG, HeaderAuth

BACKENDS = ["sqlite"] + (["postgresql"] if os.environ.get("PATERA_TEST_PG_URI") else [])


class ValuesBase(DeclarativeBaseModel):
    __abstract__ = True
    __db_name__ = "values"


class Profile(ValuesBase):
    __tablename__ = "admin_values_profiles"
    __table_args__ = (CheckConstraint("level >= 0", name="level_not_negative"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(20), unique=True)
    level: Mapped[int] = mapped_column(Integer, default=0)
    settings: Mapped[Any] = mapped_column(JSON)
    extra: Mapped[Optional[Any]] = mapped_column(
        JSON().with_variant(JSONB(), "postgresql"), nullable=True
    )

    class Meta(ModelMeta):
        expose_in_admin = True


class Visit(ValuesBase):
    __tablename__ = "admin_values_visits"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    profile_id: Mapped[int] = mapped_column(ForeignKey("admin_values_profiles.id"))

    class Meta(ModelMeta):
        expose_in_admin = True


class Tagged(ValuesBase):
    """Array columns exist in PostgreSQL only; never created here."""

    __tablename__ = "admin_values_tagged"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    numbers: Mapped[Optional[list[int]]] = mapped_column(ARRAY(Integer))


class ValuesDb(SqlDatabase):
    __db_name__ = "values"


class ValuesDatabases(SqlDatabaseManager):
    databases = [ValuesDb]


class ValuesAdmin(AdminInterface):
    pass


BASE = "/admin/en/databases/values/model/"
TABLES = [Profile.__table__, Visit.__table__]


@pytest.fixture(params=BACKENDS)
async def admin(request, make_app, client_for, tmp_path):
    uri = (
        f"sqlite+aiosqlite:///{tmp_path / 'values.db'}"
        if request.param == "sqlite"
        else os.environ["PATERA_TEST_PG_URI"]
    )
    app = make_app(
        extensions=[ValuesDatabases, ValuesAdmin],
        middleware=[HeaderAuth],
        VALUES_DB=SqlDatabaseConfig(DATABASE_URI=uri, SQLITE_FOREIGN_KEYS=True),
        VALUES_ADMIN=ADMIN_CONFIG,
        HEADER_AUTH=AuthConfig(),
    )
    db = app.get_extension(ValuesDatabases).get_database("values")
    async with client_for(app) as client:
        async with db.engine.begin() as conn:
            await conn.run_sync(ValuesBase.metadata.drop_all, tables=TABLES)
            await conn.run_sync(ValuesBase.metadata.create_all, tables=TABLES)
        try:
            yield client, db
        finally:
            async with db.engine.begin() as conn:
                await conn.run_sync(ValuesBase.metadata.drop_all, tables=TABLES)


def _form(**values: str) -> dict[str, Any]:
    return {name: (None, value) for name, value in values.items()}


async def _create(client, model: str = "Profile", **values: str):
    return await client.post(
        f"{BASE}{model}/create",
        headers=ADMIN,
        files=_form(**values),
        follow_redirects=False,
    )


async def _record(client, key: int = 1) -> dict[str, Any]:
    res = await client.get(f"{BASE}Profile/pk/id/{key}", headers=ADMIN)
    assert res.status_code == HttpStatus.OK, res.text
    return res.json()


async def _count(db, condition: str) -> int:
    async with db.engine.connect() as conn:
        query = f"SELECT count(*) FROM admin_values_profiles WHERE {condition}"
        return (await conn.execute(text(query))).scalar_one()


@pytest.mark.parametrize(
    ("submitted", "stored"),
    [
        ('{"a": 1, "č": [true, null]}', {"a": 1, "č": [True, None]}),
        ("[1, 2]", [1, 2]),
        ('"text"', "text"),
        ("12", 12),
        ("false", False),
    ],
)
async def test_json_columns_are_saved(admin, submitted, stored):
    client, _ = admin
    res = await _create(client, name="Ana", settings=submitted)
    assert res.status_code == HttpStatus.SEE_OTHER, res.text
    assert (await _record(client))["data"]["settings"] == stored


async def test_json_text_of_the_update_form_saves_the_same_value(admin):
    client, _ = admin
    # Larger than a browser's numbers can hold exactly.
    await _create(client, name="Ana", settings='{"id": 9007199254740993}')
    form = (await _record(client))["json_text"]
    assert form == {"settings": '{\n  "id": 9007199254740993\n}', "extra": ""}
    res = await client.put(
        f"{BASE}Profile/pk/id/1",
        headers=ADMIN,
        files=_form(name="Ana", settings=form["settings"], extra='{"x": 1}'),
        follow_redirects=False,
    )
    assert res.status_code == HttpStatus.SEE_OTHER, res.text
    data = (await _record(client))["data"]
    assert data["settings"] == {"id": 9007199254740993}
    assert data["extra"] == {"x": 1}


async def test_an_emptied_json_column_is_null(admin):
    client, db = admin
    await _create(client, name="Ana", settings="{}", extra="")
    assert await _count(db, "extra IS NULL") == 1
    for extra, nulls in (('{"x": 1}', 0), ("", 1)):
        await client.put(
            f"{BASE}Profile/pk/id/1",
            headers=ADMIN,
            files=_form(name="Ana", settings="{}", extra=extra),
        )
        assert await _count(db, "extra IS NULL") == nulls


@pytest.mark.parametrize("value", ["{a: 1}", "{'a': 1}", '{"a": NaN}', "[" * 100_000])
async def test_invalid_json_names_the_field(admin, value):
    client, _ = admin
    res = await _create(client, name="Ana", settings=value)
    assert res.status_code == HttpStatus.UNPROCESSABLE_ENTITY
    [detail] = res.json()["details"]
    assert detail["loc"] == ["settings"]
    assert detail["msg"].startswith("Invalid JSON")


async def test_json_inputs_in_the_forms(admin):
    client, _ = admin
    page = await client.get(f"{BASE}Profile", headers=ADMIN)
    assert page.status_code == HttpStatus.OK
    assert page.text.count('placeholder="JSON"') == 4  # two columns, two forms


def test_array_columns_take_json_lists():
    fields = [{"name": "numbers", "is_column": True}]

    def convert(value: str) -> Any:
        return form_values(Tagged, fields, {"numbers": value}, creating=True)

    assert convert('[1, "2"]') == {"numbers": [1, 2]}
    assert convert("[[1], [2]]") == {"numbers": [[1], [2]]}
    assert convert("") == {"numbers": None}
    for wrong in ('{"a": 1}', "1", '["x"]'):
        with pytest.raises(AdminFormError):
            convert(wrong)


# ---- Constraints -------------------------------------------------------------


async def test_duplicate_values_name_the_field(admin):
    client, db = admin
    for name in ("Ana", "Bo"):
        await _create(client, name=name, settings="{}")
    create = await _create(client, name="Ana", settings="{}")
    update = await client.put(
        f"{BASE}Profile/pk/id/2",
        headers=ADMIN,
        files=_form(name="Ana", settings="{}"),
    )
    for res in (create, update):
        assert res.status_code == HttpStatus.CONFLICT, res.text
        body = res.json()
        assert body["message"] == "A record with the same value already exists."
        assert [detail["loc"] for detail in body["details"]] == [["name"]]
    assert await _count(db, "1 = 1") == 2


async def test_references_between_records(admin):
    client, db = admin
    await _create(client, name="Ana", settings="{}")
    missing = await _create(client, "Visit", profile_id="99")
    assert missing.status_code == HttpStatus.CONFLICT, missing.text

    assert (
        await _create(client, "Visit", profile_id="1")
    ).status_code == HttpStatus.SEE_OTHER
    res = await client.delete(f"{BASE}Profile/pk/id/1", headers=ADMIN)
    assert res.status_code == HttpStatus.CONFLICT, res.text
    assert "other records refer to it" in res.json()["message"]
    assert await _count(db, "1 = 1") == 1


async def test_table_rules_and_values_that_do_not_fit(admin):
    client, db = admin
    res = await _create(client, name="Ana", settings="{}", level="-1")
    assert res.status_code == HttpStatus.UNPROCESSABLE_ENTITY, res.text
    if db.engine.dialect.name == "postgresql":  # SQLite does not limit lengths.
        res = await _create(client, name="A" * 21, settings="{}")
        assert res.status_code == HttpStatus.UNPROCESSABLE_ENTITY, res.text
    assert await _count(db, "1 = 1") == 0


async def test_other_database_errors_stay_server_errors(admin):
    client, db = admin
    async with db.engine.begin() as conn:
        await conn.run_sync(ValuesBase.metadata.drop_all, tables=TABLES)
    res = await _create(client, name="Ana", settings="{}")
    assert res.status_code == HttpStatus.INTERNAL_SERVER_ERROR
