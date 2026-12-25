"""
Answers for records that the database refuses.

A duplicate value or a record that others refer to is a mistake the
administrator can correct, not a server error. The database drivers report
these differently, so the kind is read from the SQLSTATE code (PostgreSQL),
the error name (SQLite) or the error number (MySQL).
"""

from __future__ import annotations

import re
from typing import Any, Optional, Type

from sqlalchemy.exc import DataError, DBAPIError
from sqlalchemy.inspection import inspect

from patera import HttpStatus
from patera.database.sql import DeclarativeBaseModel

_UNIQUE = "unique"
_FOREIGN_KEY = "foreign_key"
_NOT_NULL = "not_null"
_CHECK = "check"
_DATA = "data"

_KINDS: dict[Any, str] = {
    "23505": _UNIQUE,
    "23503": _FOREIGN_KEY,
    "23001": _FOREIGN_KEY,
    "23502": _NOT_NULL,
    "23514": _CHECK,
    "SQLITE_CONSTRAINT_UNIQUE": _UNIQUE,
    "SQLITE_CONSTRAINT_PRIMARYKEY": _UNIQUE,
    "SQLITE_CONSTRAINT_FOREIGNKEY": _FOREIGN_KEY,
    "SQLITE_CONSTRAINT_NOTNULL": _NOT_NULL,
    "SQLITE_CONSTRAINT_CHECK": _CHECK,
    1062: _UNIQUE,
    1451: _FOREIGN_KEY,
    1452: _FOREIGN_KEY,
    1048: _NOT_NULL,
    3819: _CHECK,
}

# Kind: status, message, message for the field.
_ANSWERS = {
    _UNIQUE: (
        HttpStatus.CONFLICT,
        "A record with the same value already exists.",
        "This value is already in use",
    ),
    _FOREIGN_KEY: (
        HttpStatus.CONFLICT,
        "The record refers to another record that does not exist, "
        "or other records refer to it.",
        "There is no such record",
    ),
    _NOT_NULL: (
        HttpStatus.UNPROCESSABLE_ENTITY,
        "A required value is missing.",
        "Field required",
    ),
    _CHECK: (
        HttpStatus.UNPROCESSABLE_ENTITY,
        "A value breaks a rule of the database table.",
        "",
    ),
    _DATA: (
        HttpStatus.UNPROCESSABLE_ENTITY,
        "A value does not fit its database column.",
        "",
    ),
}


def _kind(error: DBAPIError) -> Optional[str]:
    original: Any = error.orig
    state = getattr(original, "sqlstate", None) or getattr(original, "pgcode", None)
    args = getattr(original, "args", ())
    for code in (
        state,
        getattr(original, "sqlite_errorname", None),
        args[0] if args and isinstance(args[0], int) else None,
    ):
        if code in _KINDS:
            return _KINDS[code]
    # Class 22 of the SQL standard: too long, out of range and the like.
    if isinstance(error, DataError) or str(state or "").startswith("22"):
        return _DATA
    return None


def _columns(error: DBAPIError, model: Type[DeclarativeBaseModel]) -> list[str]:
    """The model's fields that the database names, if it names any."""
    original: Any = error.orig
    cause = getattr(original, "__cause__", None)
    diagnostics = getattr(original, "diag", None)
    detail = (
        getattr(cause, "detail", None)
        or getattr(diagnostics, "message_detail", None)
        or ""
    )
    table = getattr(cause, "table_name", None) or getattr(
        diagnostics, "table_name", None
    )
    column = getattr(cause, "column_name", None) or getattr(
        diagnostics, "column_name", None
    )
    names: list[str] = []
    if column:
        names = [column]
    elif match := re.search(r"\(([^()]+)\)=\(", detail):  # Key (a, b)=(1, 2)
        names = [name.strip(' "') for name in match.group(1).split(",")]
    elif match := re.search(r"constraint failed: (.+)$", str(original)):
        # SQLite: "UNIQUE constraint failed: notes.a, notes.b"
        parts = [part.strip().rpartition(".") for part in match.group(1).split(",")]
        table = parts[0][0]
        names = [name for _, _, name in parts]

    mapper = inspect(model)
    if table not in {getattr(item, "name", None) for item in mapper.tables}:
        return []  # A record that an admin hook wrote to another table.
    fields = {item.name: name for name, item in mapper.columns.items()}
    return [fields[name] for name in names if name in fields]


def constraint_answer(
    error: DBAPIError,
    model: Type[DeclarativeBaseModel],
    *,
    deleting: bool = False,
) -> Optional[tuple[HttpStatus, dict[str, Any]]]:
    """
    Status and body for a record that the database refused, or None when the
    error is not about the record's values (a lost connection, for example).
    """
    kind = _kind(error)
    if kind is None:
        return None
    if deleting:
        # Without a cascade, SQLAlchemy first empties the references to a
        # deleted record, which a NOT NULL column refuses.
        if kind not in (_FOREIGN_KEY, _NOT_NULL):
            return None
        return HttpStatus.CONFLICT, {
            "message": "The record cannot be deleted: other records refer to it.",
            "status": "error",
        }
    status, message, field_message = _ANSWERS[kind]
    names = _columns(error, model) if field_message else []
    return status, {
        "message": message,
        "status": "error",
        "details": [
            {"loc": [name], "msg": field_message, "type": kind} for name in names
        ],
    }
