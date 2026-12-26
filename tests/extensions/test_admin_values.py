"""
JSON values and database constraints in the Admin record forms.

Runs on SQLite and, with PATERA_TEST_PG_URI, PostgreSQL.
"""

from __future__ import annotations

import json
import os
from typing import Any, Optional

import pytest
from sqlalchemy import JSON, CheckConstraint, ForeignKey, Integer, String, text
from sqlalchemy.dialects.postgresql import ARRAY, BIT, INET, JSONB
from sqlalchemy.ext.hybrid import hybrid_property
from sqlalchemy.ext.mutable import MutableDict, MutableList
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.types import TypeDecorator

from patera import HttpStatus
from patera.admin import AdminInterface
from patera.admin.custom_elements import JsonInput, SelectInput
from patera.admin.exceptions import AdminModelMetaError
from patera.admin.form_values import (
    AdminFormError,
    column_python_type,
    convert_value,
    form_values,
)
from patera.admin.model_meta import check_model_meta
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


class Renamed(ValuesBase):
    """Its attributes have other names than its columns."""

    __tablename__ = "admin_values_renamed"
    key: Mapped[int] = mapped_column("renamed_id", Integer, primary_key=True)
    title: Mapped[str] = mapped_column("title_text", String(20), unique=True)
    category: Mapped[Optional[int]] = mapped_column("category_id", Integer)
    options: Mapped[Optional[Any]] = mapped_column("options_json", JSON)
    source: Mapped[str] = mapped_column("source_text", String(200), default="")
    secret: Mapped[str] = mapped_column("secret_text", String(20), default="classified")

    class Meta(ModelMeta):
        expose_in_admin = True
        custom_labels = {"title": "Headline"}
        exclude_from_table = ["secret"]
        exclude_from_create_form = ["secret"]
        exclude_from_update_form = ["secret"]
        order_table_by = ["-title"]
        custom_form_fields = [
            SelectInput(name="category", options_url="/categories"),
            JsonInput(name="options"),
            JsonInput(name="source"),
        ]


class JsonSubclass(JSON):
    cache_ok = True


class DecoratedJson(TypeDecorator):
    impl = JSON
    cache_ok = True


class TwiceDecoratedJson(TypeDecorator):
    impl = DecoratedJson
    cache_ok = True


class Shaped(ValuesBase):
    """The ways to declare a JSON column, and text that holds JSON."""

    __tablename__ = "admin_values_shaped"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    plain: Mapped[Any] = mapped_column(JSON, default=dict)
    custom: Mapped[Any] = mapped_column(JSON, default=dict)
    subclass: Mapped[Any] = mapped_column(JsonSubclass, default=dict)
    variant: Mapped[Any] = mapped_column(
        JSON().with_variant(JSONB(), "postgresql"), default=dict
    )
    decorated: Mapped[Any] = mapped_column(DecoratedJson, default=dict)
    twice: Mapped[Any] = mapped_column(TwiceDecoratedJson, default=dict)
    mutable_dict: Mapped[Any] = mapped_column(
        MutableDict.as_mutable(JSON()), default=dict
    )
    mutable_list: Mapped[Any] = mapped_column(
        MutableList.as_mutable(JSON()), default=list
    )
    note: Mapped[str] = mapped_column(String(200), default="")

    class Meta(ModelMeta):
        expose_in_admin = True
        custom_form_fields = [JsonInput(name="custom"), JsonInput(name="note")]


class ValuesDb(SqlDatabase):
    __db_name__ = "values"


class ValuesDatabases(SqlDatabaseManager):
    databases = [ValuesDb]


class ValuesAdmin(AdminInterface):
    pass


BASE = "/admin/en/databases/values/model/"
TABLES = [
    Profile.__table__,
    Visit.__table__,
    Renamed.__table__,
    Shaped.__table__,
]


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


JSON_VALUES = [{"a": 1, "č": [True, None]}, [1, 2], "text", 12, None]


@pytest.mark.parametrize(
    ("column", "values"),
    [
        *((name, JSON_VALUES) for name in ("plain", "custom", "subclass", "variant")),
        # SQLAlchemy inserts the default for None in a decorated column.
        ("decorated", JSON_VALUES[:-1]),
        ("twice", JSON_VALUES[:-1]),
        ("mutable_dict", JSON_VALUES[:1]),
        ("mutable_list", JSON_VALUES[1:2]),
    ],
)
async def test_every_kind_of_json_column_stores_the_value(admin, column, values):
    client, db = admin

    async def stored(key: int) -> tuple[Any, str]:
        """The value as the model reads it, and the text in the database."""
        async with db.create_session() as session:
            record = await session.get(Shaped, key)
            query = f"SELECT CAST({column} AS TEXT) FROM admin_values_shaped"
            raw = await session.execute(text(f"{query} WHERE id = {key}"))
            return getattr(record, column), raw.scalar_one()

    for key, value in enumerate(values, start=1):
        submitted = json.dumps(value)
        res = await _create(client, "Shaped", **{column: submitted})
        assert res.status_code == HttpStatus.SEE_OTHER, res.text
        read, raw = await stored(key)
        # JSON text saved as a JSON string would load as that text.
        assert read == value and json.loads(raw) == value

        # The update form shows the value and saves it unchanged.
        url = f"{BASE}Shaped/pk/id/{key}"
        shown = (await client.get(url, headers=ADMIN)).json()["json_text"][column]
        assert json.loads(shown or "null") == value
        for update in ("{}" if column != "mutable_list" else "[]", submitted):
            res = await client.put(
                url,
                headers=ADMIN,
                files=_form(**{column: update}),
                follow_redirects=False,
            )
            assert res.status_code == HttpStatus.SEE_OTHER, res.text
            read, raw = await stored(key)
            assert read == json.loads(update) and json.loads(raw) == read


async def test_json_input_on_a_text_column_stores_the_text(admin):
    client, db = admin
    await _create(client, "Shaped", note='{"a":  1}')
    async with db.engine.connect() as conn:
        query = text("SELECT note FROM admin_values_shaped")
        assert (await conn.execute(query)).scalar_one() == '{"a":  1}'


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


@pytest.mark.parametrize(
    "value",
    [
        "{a: 1}",
        "{'a': 1}",
        '{"a": NaN}',
        # pytest puts the test id in an environment variable, which Windows
        # limits to 32767 characters.
        pytest.param("[" * 100_000, id="deeply_nested"),
    ],
)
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


def test_column_types_without_a_python_type_keep_the_text():
    # SQLAlchemy 2.0 knows no Python type for these; 2.1 names one of its own.
    for column_type in (INET(), BIT(3)):
        assert convert_value(column_python_type(column_type), "101") == "101"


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


# ---- Attribute names that differ from the column names -------------------------


async def test_attributes_with_other_names_than_their_columns(admin):
    client, _ = admin
    for title in ("a", "b"):
        res = await _create(
            client, "Renamed", title=title, category="3", options="[1]", secret="x"
        )
        assert res.status_code == HttpStatus.SEE_OTHER, res.text

    page = await client.get(f"{BASE}Renamed", headers=ADMIN)
    assert page.status_code == HttpStatus.OK
    assert "Headline" in page.text and "classified" not in page.text
    assert "/pk/key/2" in page.text
    assert page.text.index("/pk/key/2") < page.text.index("/pk/key/1")

    url = f"{BASE}Renamed/pk/key/2"
    record = (await client.get(url, headers=ADMIN)).json()
    assert record["data"]["title"] == "b" and record["data"]["category"] == 3
    assert record["data"]["secret"] == "classified"  # not settable from the form
    assert record["json_text"] == {"options": "[\n  1\n]"}

    res = await client.put(
        url, headers=ADMIN, files=_form(title="a"), follow_redirects=False
    )
    assert res.status_code == HttpStatus.CONFLICT
    assert res.json()["details"][0]["loc"] == ["title"]
    res = await client.put(
        url,
        headers=ADMIN,
        files=_form(title="c", category="", options='{"x": 1}', source='{"y": 2}'),
        follow_redirects=False,
    )
    assert res.status_code == HttpStatus.SEE_OTHER, res.text
    data = (await client.get(url, headers=ADMIN)).json()["data"]
    assert (data["title"], data["category"]) == ("c", None)
    assert (data["options"], data["source"]) == ({"x": 1}, '{"y": 2}')

    res = await client.delete(url, headers=ADMIN, follow_redirects=False)
    assert res.status_code == HttpStatus.SEE_OTHER, res.text
    assert (await client.get(url, headers=ADMIN)).status_code == HttpStatus.NOT_FOUND


# ---- Input fields --------------------------------------------------------------


@pytest.mark.parametrize("name", ["options", "source"])
async def test_json_input_refuses_invalid_text(admin, name):
    client, _ = admin
    res = await _create(client, "Renamed", title="a", **{name: "{x}"})
    assert res.status_code == HttpStatus.UNPROCESSABLE_ENTITY, res.text
    [detail] = res.json()["details"]
    assert detail["loc"] == [name] and detail["msg"].startswith("Invalid JSON")


def test_json_input_renders_a_text_area():
    html = str(
        JsonInput(name="options", value={"č": "<b>"}, rows=3).render(
            {"name": "options", "label": "Options", "required": True, "form": "update"}
        )
    )
    assert html.startswith('<json-input data-field-name="options"><textarea ')
    assert 'id="update-field-options"' in html and " required" in html
    assert 'rows="3"' in html and 'placeholder="JSON"' in html
    assert '>\n{\n  "č": "&lt;b&gt;"\n}</textarea>' in html


def test_select_input_that_fetches_its_options():
    element = SelectInput(
        name="category",
        options_url="/categories?kind=a&all=1",
        value=2,
        placeholder="Choose",
        error_message="<none>",
    )
    html = str(element.render({"name": "category", "required": True}))
    assert html.startswith('<select-input data-field-name="category"')
    assert 'data-options-url="/categories?kind=a&amp;all=1"' in html
    assert 'data-value="2"' in html and 'data-placeholder="Choose"' in html
    assert (
        '<select name="category" id="create-field-category" required '
        'class="form-select"></select>'
    ) in html
    assert "&lt;none&gt;" in html
    assert element.converts_value


@pytest.mark.parametrize("choices", [{}, {"options": {1: "A"}, "options_url": "/x"}])
def test_select_input_has_one_source_of_options(choices):
    with pytest.raises(ValueError, match="either options or options_url"):
        SelectInput(name="category", **choices)


async def test_input_scripts_are_served(admin):
    client, _ = admin
    for name in ("index", "selectInput", "jsonInput"):
        res = await client.get(f"/admin/en/_static/js/inputs/{name}.js")
        assert res.status_code == HttpStatus.OK


# ---- Field names in Meta -------------------------------------------------------


class Labelled(ValuesBase):
    """Never exposed or created; the tests replace its Meta."""

    __tablename__ = "admin_values_labelled"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    metadata_: Mapped[str] = mapped_column("metadata", String(20))
    _title: Mapped[str] = mapped_column("title", String(20))

    @hybrid_property
    def title(self) -> str:
        return self._title


def _set_meta(monkeypatch, model=Labelled, base=ModelMeta, **settings):
    monkeypatch.setattr(model, "Meta", type("Meta", (base,), settings))


@pytest.mark.parametrize(
    ("setting", "value"),
    [
        ("exclude_from_table", ["metadata"]),
        ("exclude_from_create_form", ["metadata"]),
        ("exclude_from_update_form", ["metadata"]),
        ("custom_labels", {"metadata": "Data"}),
        ("custom_form_fields", [JsonInput(name="metadata")]),
        ("form_fields_order", ["metadata"]),
        ("table_fields_order", ["metadata"]),
        ("order_table_by", ["-metadata"]),
    ],
)
def test_meta_with_a_column_name_is_an_error(monkeypatch, setting, value):
    _set_meta(monkeypatch, **{setting: value})
    with pytest.raises(AdminModelMetaError) as error:
        check_model_meta(Labelled)
    assert str(error.value) == (
        f"Meta.{setting} of Labelled names the database column 'metadata'; "
        "use the attribute 'metadata_'."
    )


def test_meta_error_covers_inherited_settings_and_lists_every_mistake(monkeypatch):
    shared = type("Meta", (ModelMeta,), {"exclude_from_table": ["metadata", "title"]})
    _set_meta(monkeypatch, base=shared)
    with pytest.raises(AdminModelMetaError) as error:
        check_model_meta(Labelled)
    assert len(str(error.value).splitlines()) == 2


def test_meta_accepts_attributes_extra_fields_and_hybrid_ordering(monkeypatch):
    _set_meta(
        monkeypatch,
        add_to_form={"metadata": str},
        exclude_from_table=["metadata_"],
        custom_labels={"metadata": "Data"},
        order_table_by=["-title"],
    )
    assert check_model_meta(Labelled) == []


def test_meta_with_an_unknown_name_is_a_warning(monkeypatch):
    _set_meta(monkeypatch, exclude_from_table=["metdata_"])
    assert check_model_meta(Labelled) == [
        "Meta.exclude_from_table of Labelled names an unknown field 'metdata_'."
    ]
    # A shared Meta can name fields that only some of the models have.
    _set_meta(monkeypatch, base=Labelled.Meta)
    assert check_model_meta(Labelled) == []


async def test_admin_does_not_start_with_a_column_name_in_meta(
    monkeypatch, make_app, client_for, tmp_path
):
    app = make_app(
        extensions=[ValuesDatabases, ValuesAdmin],
        middleware=[HeaderAuth],
        VALUES_DB=SqlDatabaseConfig(
            DATABASE_URI=f"sqlite+aiosqlite:///{tmp_path / 'values.db'}"
        ),
        VALUES_ADMIN=ADMIN_CONFIG,
        HEADER_AUTH=AuthConfig(),
    )
    _set_meta(monkeypatch, expose_in_admin=True, exclude_from_table=["metadata"])
    with pytest.raises(AdminModelMetaError, match="use the attribute 'metadata_'"):
        async with client_for(app):
            pytest.fail("the application started")


async def test_a_model_found_after_the_startup_is_checked_when_opened(
    admin, monkeypatch
):
    client, _ = admin
    _set_meta(monkeypatch, expose_in_admin=True, exclude_from_table=["metadata"])
    res = await client.get(f"{BASE}Labelled", headers=ADMIN)
    assert res.status_code == HttpStatus.INTERNAL_SERVER_ERROR
    page = await client.get(f"{BASE}Profile", headers=ADMIN)
    assert page.status_code == HttpStatus.OK
