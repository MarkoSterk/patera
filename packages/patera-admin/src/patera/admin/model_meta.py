"""
Checks that the ``Meta`` settings of a model name fields that exist.

Admin names fields by the model's attributes. A database column's name in
``Meta.exclude_from_table`` would hide nothing, so it is an error.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Iterator, Type

from sqlalchemy.inspection import inspect

from .exceptions import AdminModelMetaError

if TYPE_CHECKING:
    from patera.database.sql import DeclarativeBaseModel

_FIELD_SETTINGS = (
    "exclude_from_table",
    "exclude_from_create_form",
    "exclude_from_update_form",
    "custom_labels",
    "custom_form_fields",
    "form_fields_order",
    "table_fields_order",
    "order_table_by",
)


def check_model_meta(model: Type["DeclarativeBaseModel"]) -> list[str]:
    """
    Raises AdminModelMetaError when a setting names a database column whose
    attribute has another name. Returns a warning for every other unknown
    name. Settings inherited from a shared ``Meta`` give no warnings, because
    they can name fields that only some of the models have.
    """
    mapper = inspect(model)
    fields = {*mapper.columns.keys(), *model.add_to_form()}
    renamed = {
        column.name: name
        for name, column in mapper.columns.items()
        if column.name not in fields
    }
    errors: list[str] = []
    warnings: list[str] = []

    for setting in _FIELD_SETTINGS:
        own = setting in vars(model.Meta) and "Meta" in vars(model)
        # Records can also be ordered by hybrid properties and the like.
        sortable = (
            set(mapper.all_orm_descriptors.keys())
            if setting == "order_table_by"
            else set()
        )
        for name in _names(model, setting):
            if name in fields or name in sortable:
                continue
            place = f"Meta.{setting} of {model.__name__}"
            if name in renamed:
                errors.append(
                    f"{place} names the database column '{name}'; "
                    f"use the attribute '{renamed[name]}'."
                )
            elif own and not hasattr(model, name):
                warnings.append(f"{place} names an unknown field '{name}'.")

    if errors:
        raise AdminModelMetaError("\n".join(errors))
    return warnings


def _names(model: Type["DeclarativeBaseModel"], setting: str) -> Iterator[str]:
    for entry in getattr(model.Meta, setting, None) or ():
        if setting == "custom_form_fields":
            yield entry.name
        elif setting == "order_table_by":
            yield entry.removeprefix("-")
        else:
            yield entry
