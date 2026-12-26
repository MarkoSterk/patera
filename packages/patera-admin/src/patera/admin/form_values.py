"""
Typed values from the Admin record forms.

A browser form sends every value as text: "31" for a number, "true" for a
ticked checkbox and nothing at all for an unticked one. Models without a
validation schema of their own get their form converted here, from the
column types: only the fields the form shows are kept, each value is
converted to the column's Python type, and an unticked checkbox is False.
Record keys in Admin URLs are converted the same way. JSON and array columns
are edited as JSON text.
"""

from __future__ import annotations

import json
from enum import Enum
from typing import Any, Mapping, Optional, Type, get_origin

from pydantic import TypeAdapter, ValidationError
from pydantic.errors import PydanticSchemaGenerationError
from sqlalchemy import ARRAY, JSON, null
from sqlalchemy.inspection import inspect
from sqlalchemy.types import TypeDecorator

from patera.database.sql import DeclarativeBaseModel

TRUE_VALUES = frozenset({"true", "on", "1", "yes"})


class AdminFormError(ValueError):
    """Form values that do not fit their fields; ``errors`` lists them."""

    def __init__(self, errors: list[dict[str, Any]]) -> None:
        super().__init__("Invalid record data.")
        self.errors = errors


def _undecorated(column_type: Any) -> Any:
    """The column type without the TypeDecorators around it."""
    while isinstance(column_type, TypeDecorator):
        column_type = column_type.impl
    return column_type


def column_python_type(column_type: Any) -> Any:
    """
    The Python type of a column's values, or None when it cannot be told.

    JSON columns are recognised by the column type and count as dict, because
    their own ``python_type`` depends on SQLAlchemy: dict in 2.0, object in
    2.1, and unknown inside a TypeDecorator. Unknown types raise an error in
    2.0 and are object in 2.1.
    """
    if isinstance(_undecorated(column_type), JSON):
        return dict
    try:
        python_type = column_type.python_type
    except NotImplementedError:
        return None
    return None if python_type is object else python_type


def _python_type(model: Type[DeclarativeBaseModel], field: dict[str, Any]) -> Any:
    """The Python type of a form field, or None when it cannot be told."""
    if not field.get("is_column", True):
        return model.add_to_form().get(field["name"])
    return column_python_type(inspect(model).columns[field["name"]].type)


def _nullable(model: Type[DeclarativeBaseModel], field: dict[str, Any]) -> bool:
    if not field.get("is_column", True):
        return True
    return bool(inspect(model).columns[field["name"]].nullable)


def is_json_type(python_type: Any) -> bool:
    """Whether values of ``python_type`` are edited as JSON text."""
    return (get_origin(python_type) or python_type) in (dict, list)


def _column_type(model: Type[DeclarativeBaseModel], name: str) -> Any:
    """The type of a column, without the TypeDecorators around it."""
    return _undecorated(inspect(model).columns[name].type)


def _reject_constant(name: str) -> Any:
    raise ValueError(f"Invalid JSON: {name} is not a JSON value")


def _parse_json(text: str) -> Any:
    """Reads JSON text. Raises ValueError with the place of a mistake."""
    try:
        return json.loads(text, parse_constant=_reject_constant)
    except json.JSONDecodeError as exc:
        raise ValueError(
            f"Invalid JSON: {exc.msg} (line {exc.lineno}, column {exc.colno})"
        ) from None
    except RecursionError:
        raise ValueError("Invalid JSON: nested too deeply") from None


def _array_items(item_type: Any, value: Any) -> Any:
    """Converts the text items of a (nested) array to the item type."""
    if isinstance(value, list):
        return [_array_items(item_type, item) for item in value]
    return convert_value(item_type, value)


def _json_value(
    model: Type[DeclarativeBaseModel],
    field: dict[str, Any],
    python_type: Any,
    text: str,
) -> Any:
    """
    The value of a field edited as JSON text. A JSON column takes any JSON
    value; other fields need an object or a list. Raises ValueError.
    """
    value = _parse_json(text)
    if field.get("is_column", True):
        column_type = _column_type(model, field["name"])
        if isinstance(column_type, JSON):
            return value
        if isinstance(column_type, ARRAY) and isinstance(value, list):
            try:
                item_type = column_type.item_type.python_type
            except NotImplementedError:
                item_type = None
            return _array_items(item_type, value)
    try:
        return TypeAdapter(python_type).validate_python(value)
    except ValidationError as exc:
        raise ValueError(exc.errors()[0]["msg"]) from None


def json_text(model: Type[DeclarativeBaseModel], record: Any) -> dict[str, str]:
    """
    The JSON text of a record's JSON and array columns, for the update form.
    It is written here because browsers round large numbers in parsed JSON.
    """
    texts: dict[str, str] = {}
    for name in inspect(model).columns.keys():
        field = {"name": name, "is_column": True}
        if not is_json_type(_python_type(model, field)):
            continue
        value = getattr(record, name)
        texts[name] = (
            ""
            if value is None
            else json.dumps(value, ensure_ascii=False, indent=2, default=str)
        )
    return texts


def store_empty_json_as_null(record: Any, values: Mapping[str, Any]) -> None:
    """
    Makes emptied JSON columns NULL in the database. SQLAlchemy stores None
    in a JSON column as the JSON value ``null``, which IS NULL does not find.
    """
    model = type(record)
    state = inspect(record)
    for name, column in inspect(model).columns.items():
        if (
            name in values
            and column.nullable
            and isinstance(_column_type(model, name), JSON)
            and getattr(record, name) is None
            and state.attrs[name].history.has_changes()
        ):
            setattr(record, name, null())


def convert_value(python_type: Any, value: Any) -> Any:
    """Converts one submitted value to ``python_type``. Raises ValueError."""
    if python_type is None or not isinstance(value, str):
        return value
    if python_type is bool:
        return value.strip().lower() in TRUE_VALUES
    if isinstance(python_type, type) and issubclass(python_type, Enum):
        try:
            return python_type(value)
        except ValueError:
            try:
                return python_type[value]
            except KeyError:
                raise ValueError(f"{value!r} is not one of the choices") from None
    try:
        return TypeAdapter(python_type).validate_python(value)
    except PydanticSchemaGenerationError:
        # A class of the database driver or of SQLAlchemy, such as BitString.
        return value
    except ValidationError as exc:
        raise ValueError(exc.errors()[0]["msg"]) from None


def form_values(
    model: Type[DeclarativeBaseModel],
    fields: list[dict[str, Any]],
    data: Mapping[str, Any],
    *,
    creating: bool,
) -> dict[str, Any]:
    """
    The values of the submitted form, converted for ``model``.

    - Only fields in ``fields`` (the form's fields) are kept; anything else
      in the request is ignored, so hidden fields cannot be set.
    - A checkbox that was not sent is False.
    - An empty value of a non-text field is None for a nullable column and
      left out otherwise (the column default applies on create).
    - On create, a required field without a value is an error.
    - JSON and array columns, and dict and list fields, take JSON text.
    - Custom form fields keep the value their element sends, unless the
      element sets ``converts_value`` (DateInput), which converts it like a
      generated input. An element with ``json_text`` (JsonInput) takes only
      valid JSON, for text columns too.

    Raises AdminFormError listing every field that does not fit.
    """
    values: dict[str, Any] = {}
    errors: list[dict[str, Any]] = []
    for field in fields:
        name = field["name"]
        python_type = _python_type(model, field)
        custom_field = field.get("custom_field")
        if custom_field is not None and not getattr(
            custom_field, "converts_value", False
        ):
            if name in data:
                values[name] = data[name]
            continue
        if python_type is bool:
            values[name] = convert_value(bool, data.get(name, "false"))
            continue
        if name not in data:
            if creating and field.get("required"):
                errors.append(_error(name, "Field required", "missing"))
            continue
        value = data[name]
        if isinstance(value, str) and value.strip() == "" and python_type is not str:
            if _nullable(model, field):
                values[name] = None
            elif creating and field.get("required"):
                errors.append(_error(name, "Field required", "missing"))
            continue
        try:
            if is_json_type(python_type) and isinstance(value, str):
                values[name] = _json_value(model, field, python_type, value)
            else:
                if getattr(custom_field, "json_text", False) and str(value).strip():
                    _parse_json(str(value))  # a text column that holds JSON
                values[name] = convert_value(python_type, value)
        except ValueError as exc:
            errors.append(_error(name, str(exc), "invalid"))
    if errors:
        raise AdminFormError(errors)
    return values


def primary_key_values(
    model: Type[DeclarativeBaseModel], pk_values: Mapping[str, str]
) -> Optional[dict[str, Any]]:
    """
    The record key from an Admin URL, converted to the key columns' types,
    or None when it names other columns or does not fit them.
    """
    mapper = inspect(model)
    columns = {
        mapper.get_property_by_column(column).key: column
        for column in mapper.primary_key
    }
    if set(pk_values) != set(columns):
        return None
    converted: dict[str, Any] = {}
    for name, value in pk_values.items():
        python_type = column_python_type(columns[name].type)
        try:
            converted[name] = convert_value(python_type, value)
        except ValueError:
            return None
    return converted


def _error(name: str, message: str, kind: str) -> dict[str, Any]:
    return {"loc": [name], "msg": message, "type": kind}
