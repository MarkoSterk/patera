from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from enum import Enum
from typing import Any, Optional, Type, cast

from pydantic import BaseModel, ValidationError
from sqlalchemy import (
    Boolean,
    Date,
    DateTime,
    Enum as SqlEnum,
    Float,
    Integer,
    Numeric,
    String,
    Text,
    asc,
    desc,
)
from sqlalchemy.exc import DBAPIError
from sqlalchemy.inspection import inspect

from patera import Patera, Request, Response, MediaType, HttpStatus
from patera.controller import (
    get,
    post,
    consumes,
    delete,
    put,
)
from patera.database.sql import DeclarativeBaseModel, SqlDatabase
from patera.auth import role_required

from .admin_base_controller import _AdminBaseController
from .admin_interface import Permissions, exposed_models
from .constraint_errors import constraint_answer
from .form_values import (
    AdminFormError,
    form_values,
    is_json_type,
    json_text,
    primary_key_values,
    store_empty_json_as_null,
)
from .pagination import page_items
from .exceptions import (
    AdminUnknownMigrationException,
    AdminUnknownModelException,
    AdminUnknownDatabaseException,
    AdminRecordNotFound,
    AdminLoginRequiredException,
    AdminAuthorizationRequiredException,
)


class RecordQuery(BaseModel):
    page: int = 1
    per_page: int = 20


class _AdminDbController(_AdminBaseController[Patera]):
    @get("/<string:db_name>")
    @role_required(
        Permissions.ADMIN_CAN_ENTER,
        Permissions.ADMIN_CAN_VIEW,
        require_all=True,
        raise_authentication_exception=AdminLoginRequiredException,
        raise_authorization_exception=AdminAuthorizationRequiredException,
    )
    async def database_overview(self, req: Request, db_name: str) -> Response:
        """
        Database overview page.
        """
        db: SqlDatabase = self.get_db(db_name)

        db_models = exposed_models(db)

        overview = await db.collect_db_overview()
        migrations, migrations_error = await self._migrations_status(db)

        return await req.res.html(
            "_admin/databases/db_overview.html",
            {
                **self.admin_interface.context_variables,
                "db_overview": overview,
                "db_tables": db_models,
                "db": db,
                "migrations": migrations,
                "migrations_error": migrations_error,
            },
        )

    @get("/<string:db_name>/migrations/<string:script_name>")
    @role_required(
        Permissions.ADMIN_CAN_ENTER,
        Permissions.ADMIN_CAN_VIEW,
        require_all=True,
        raise_authentication_exception=AdminLoginRequiredException,
        raise_authorization_exception=AdminAuthorizationRequiredException,
    )
    async def migration_script(
        self, req: Request, db_name: str, script_name: str
    ) -> Response:
        """
        A migration script of the database, read-only. Only scripts in the
        database's migration folder can be shown.
        """
        db: SqlDatabase = self.get_db(db_name)
        migrations = getattr(db, "migrations", None)
        try:
            if migrations is None:
                raise KeyError(script_name)
            text = migrations.script(script_name)
        except KeyError:
            raise AdminUnknownMigrationException(script_name, db_name) from None
        return await req.res.html(
            "_admin/databases/migration_script.html",
            {
                **self.admin_interface.context_variables,
                "db": db,
                "script_name": script_name,
                "script_text": text,
            },
        )

    async def _migrations_status(self, db: SqlDatabase) -> tuple[Any, Optional[str]]:
        """
        The database's migration status (patera-migrate), or None when the
        database does not use migrations. Admin finds it through the
        database's ``migrations`` attribute, so it does not import the
        package. A failure is reported on the page instead of failing it.
        """
        migrations = getattr(db, "migrations", None)
        if migrations is None or not hasattr(migrations, "status"):
            return None, None
        try:
            return await migrations.status(), None
        except Exception as exc:  # pylint: disable=broad-exception-caught
            self.admin_interface.app.logger.warning(
                f"Admin could not read the migrations of {db.db_name!r}: {exc}"
            )
            return None, str(exc)

    @get("/<string:db_name>/model/<string:model_name>")
    @role_required(
        Permissions.ADMIN_CAN_ENTER,
        Permissions.ADMIN_CAN_VIEW,
        require_all=True,
        raise_authentication_exception=AdminLoginRequiredException,
        raise_authorization_exception=AdminAuthorizationRequiredException,
    )
    async def get_list(self, req: Request, db_name: str, model_name: str) -> Response:
        """
        Gets paginated list of model records.

        Uses:
        - model.Meta.order_table_by for SQL ordering
        - model.Meta.table_fields_order for table column order
        - model.Meta.exclude_from_table for visible table/view fields
        - model.Meta.form_fields_order for create/update form field order
        """
        try:
            db: SqlDatabase = self.get_db(db_name)
            model: Type[DeclarativeBaseModel] = self.get_model(model_name, db_name)

            query_params = RecordQuery(**req.query_parameters)  # type: ignore[arg-type]

            async with db.create_session() as session:
                query = model.query(session)
                query = self.apply_meta_table_ordering(query, model)

                records = await query.paginate(
                    page=query_params.page,
                    per_page=query_params.per_page,
                )

            table_columns = self.get_admin_table_columns(model)
            create_fields = self.get_admin_create_form_fields(model)
            update_fields = self.get_admin_update_form_fields(model)
            view_fields = self.get_admin_view_fields(model)

            return await req.res.html(
                "_admin/databases/db_records_table.html",
                {
                    **self.admin_interface.context_variables,
                    "db_name": db_name,
                    "model_name": model_name,
                    "table_name": model.__tablename__,
                    "records": records,
                    "current_page": query_params.page,
                    "current_per_page": query_params.per_page,
                    "table_columns": table_columns,
                    "create_fields": create_fields,
                    "update_fields": update_fields,
                    "view_fields": view_fields,
                    "pagination_pages": page_items(records.page, records.pages),
                    "records_page_url": lambda number: self.admin_interface.url_for(
                        "_AdminDbController.get_list",
                        db_name=db_name,
                        model_name=model_name,
                        page=number,
                        per_page=records.per_page,
                    ),
                    "get_record_value": self.get_record_value,
                    "get_record_primary_key_value": self.get_record_primary_key_value,
                    "render_custom_form_field": self.render_custom_form_field,
                    "model": model,
                    "db": db,
                },
            )
        except (AdminUnknownModelException, AdminUnknownDatabaseException):
            return await self.error_page(
                req,
                HttpStatus.NOT_FOUND,
                "Invalid action",
                "Unknown database or model",
            )
        except ValidationError:
            return await self.error_page(
                req,
                HttpStatus.BAD_REQUEST,
                "Invalid record query",
                "Invalid query parameters. Please provide page[int] and per_page[int]",
            )
        except Exception as e:
            self.app.logger.exception(e)
            return await self.error_page(
                req,
                HttpStatus.INTERNAL_SERVER_ERROR,
                "Internal server error",
                "Failed to load table records.",
            )

    @get("/<string:db_name>/model/<string:model_name>/pk/<path:pk_values_str>")
    @role_required(
        Permissions.ADMIN_CAN_ENTER,
        Permissions.ADMIN_CAN_VIEW,
        require_all=True,
        raise_authentication_exception=AdminLoginRequiredException,
        raise_authorization_exception=AdminAuthorizationRequiredException,
    )
    async def get_record(
        self,
        req: Request,
        db_name: str,
        model_name: str,
        pk_values_str: str,
    ) -> Response:
        """
        Fetches a single record.

        Returns:
        - data: raw serialized column data for update forms
        - json_text: the JSON and array columns as text, for update forms
        - fields: ordered/labeled readonly field list for the view dialog
        """
        try:
            pk_values = self.path_pairs_to_dict(pk_values_str)
            db: SqlDatabase = self.get_db(db_name)
            model: Type[DeclarativeBaseModel] = self.get_model(model_name, db_name)

            async with db.create_session() as session:
                record = await self.find_record(session, model, pk_values)

            if record is None:
                raise AdminRecordNotFound(db_name, model_name)

            serialized_record = self.serialize_record(record, model)

            return req.res.json(
                {
                    "message": "Record fetched successfully.",
                    "status": "success",
                    "data": serialized_record,
                    "json_text": json_text(model, record),
                    "fields": self.serialize_record_view_fields(
                        serialized_record,
                        model,
                    ),
                }
            ).status(HttpStatus.OK)

        except AdminRecordNotFound:
            return req.res.json(
                {
                    "message": "Record not found.",
                    "status": "error",
                }
            ).status(HttpStatus.NOT_FOUND)

        except (AdminUnknownDatabaseException, AdminUnknownModelException):
            raise
        except Exception as e:
            self.app.logger.exception(e)
            return req.res.json(
                {
                    "message": (
                        f"Failed to fetch record from database {db_name} "
                        f"and table {model_name}"
                    ),
                    "status": "error",
                }
            ).status(HttpStatus.INTERNAL_SERVER_ERROR)

    @post("/<string:db_name>/model/<string:model_name>/create")
    @consumes(MediaType.MULTIPART_FORM_DATA)
    @role_required(
        Permissions.ADMIN_CAN_ENTER,
        Permissions.ADMIN_CAN_CREATE,
        require_all=True,
        raise_authentication_exception=AdminLoginRequiredException,
        raise_authorization_exception=AdminAuthorizationRequiredException,
    )
    async def create_record(
        self,
        req: Request,
        db_name: str,
        model_name: str,
    ) -> Response:
        """
        Creates a new database record from the admin create form.

        Uses:
        - model.Meta.create_validation_schema
        """
        try:
            db: SqlDatabase = self.get_db(db_name)
            model: Type[DeclarativeBaseModel] = self.get_model(model_name, db_name)

            validation_schema: Optional[Type[BaseModel]] = (
                model.create_validation_schema()
            )

            form_data = await req.form_and_files()

            if validation_schema:
                form_data = validation_schema.model_validate(form_data).model_dump()
            else:
                form_data = form_values(
                    model,
                    self.get_admin_create_form_fields(model),
                    form_data,
                    creating=True,
                )

            async with db.create_session() as session:
                async with session.begin():
                    record = model()
                    await record.admin_create(form_data)
                    if validation_schema is None:
                        store_empty_json_as_null(record, form_data)
                    session.add(record)
                    await session.flush()

            return req.res.redirect(
                self.admin_interface.url_for(
                    "_AdminDbController.get_list",
                    db_name=db_name,
                    model_name=model_name,
                )
            )
        except ValidationError as e:
            return req.res.json(
                {
                    "message": "Invalid record data.",
                    "status": "error",
                    "details": e.errors(include_input=False, include_context=False),
                }
            ).status(HttpStatus.UNPROCESSABLE_ENTITY)
        except AdminFormError as e:
            return req.res.json(
                {
                    "message": "Invalid record data.",
                    "status": "error",
                    "details": e.errors,
                }
            ).status(HttpStatus.UNPROCESSABLE_ENTITY)
        except (AdminUnknownDatabaseException, AdminUnknownModelException):
            raise
        except Exception as e:
            if isinstance(e, DBAPIError) and (answer := constraint_answer(e, model)):
                status, body = answer
                return req.res.json(body).status(status)
            self.app.logger.exception(e)
            return req.res.json(
                {
                    "message": (
                        f"Failed to create record in database {db_name} "
                        f"and table {model_name}"
                    ),
                    "status": "error",
                }
            ).status(HttpStatus.INTERNAL_SERVER_ERROR)

    @delete("/<string:db_name>/model/<string:model_name>/pk/<path:pk_values_str>")
    @role_required(
        Permissions.ADMIN_CAN_ENTER,
        Permissions.ADMIN_CAN_DELETE,
        require_all=True,
        raise_authentication_exception=AdminLoginRequiredException,
        raise_authorization_exception=AdminAuthorizationRequiredException,
    )
    async def delete_record(
        self,
        req: Request,
        db_name: str,
        model_name: str,
        pk_values_str: str,
    ) -> Response:
        try:
            pk_values = self.path_pairs_to_dict(pk_values_str)
            db: SqlDatabase = self.get_db(db_name)
            model: Type[DeclarativeBaseModel] = self.get_model(model_name, db_name)

            async with db.create_session() as session:
                async with session.begin():
                    record = await self.find_record(session, model, pk_values)

                    if record is None:
                        raise AdminRecordNotFound(db_name, model_name)

                    await record.admin_delete()
                    await session.delete(record)

            return req.res.redirect(
                self.admin_interface.url_for(
                    "_AdminDbController.get_list",
                    db_name=db_name,
                    model_name=model_name,
                )
            )
        except AdminFormError as e:
            # The model's admin_delete() hook refused: show its reason.
            reason = e.errors[0].get("msg") if e.errors else None
            return req.res.json(
                {
                    "message": reason or "The record cannot be deleted.",
                    "status": "error",
                    "details": e.errors,
                }
            ).status(HttpStatus.UNPROCESSABLE_ENTITY)
        except AdminRecordNotFound:
            return req.res.json(
                {
                    "message": "Record not found.",
                    "status": "error",
                }
            ).status(HttpStatus.NOT_FOUND)
        except (AdminUnknownDatabaseException, AdminUnknownModelException):
            raise
        except Exception as e:
            if isinstance(e, DBAPIError) and (
                answer := constraint_answer(e, model, deleting=True)
            ):
                status, body = answer
                return req.res.json(body).status(status)
            self.app.logger.exception(e)
            return req.res.json(
                {
                    "message": (
                        f"Failed to delete record in database {db_name} "
                        f"and table {model_name}"
                    ),
                    "status": "error",
                }
            ).status(HttpStatus.INTERNAL_SERVER_ERROR)

    @put("/<string:db_name>/model/<string:model_name>/pk/<path:pk_values_str>")
    @role_required(
        Permissions.ADMIN_CAN_ENTER,
        Permissions.ADMIN_CAN_EDIT,
        require_all=True,
        raise_authentication_exception=AdminLoginRequiredException,
        raise_authorization_exception=AdminAuthorizationRequiredException,
    )
    async def update_record(
        self,
        req: Request,
        db_name: str,
        model_name: str,
        pk_values_str: str,
    ) -> Response:
        """
        Updates an existing database record.

        Uses:
        - model.Meta.update_validation_schema
        """
        try:
            pk_values = self.path_pairs_to_dict(pk_values_str)
            db: SqlDatabase = self.get_db(db_name)
            model: Type[DeclarativeBaseModel] = self.get_model(model_name, db_name)

            validation_schema: Optional[Type[BaseModel]] = (
                model.update_validation_schema()
            )

            form_data = await req.form_and_files()

            if validation_schema:
                form_data = validation_schema.model_validate(form_data).model_dump()
            else:
                form_data = form_values(
                    model,
                    self.get_admin_update_form_fields(model),
                    form_data,
                    creating=False,
                )

            async with db.create_session() as session:
                async with session.begin():
                    record = await self.find_record(session, model, pk_values)

                    if record is None:
                        raise AdminRecordNotFound(db_name, model_name)

                    await record.admin_update(form_data)
                    if validation_schema is None:
                        store_empty_json_as_null(record, form_data)
                    session.add(record)
                    await session.flush()

            return req.res.redirect(
                self.admin_interface.url_for(
                    "_AdminDbController.get_list",
                    db_name=db_name,
                    model_name=model_name,
                )
            )
        except ValidationError as e:
            return req.res.json(
                {
                    "message": "Invalid record data.",
                    "status": "error",
                    "details": e.errors(include_input=False, include_context=False),
                }
            ).status(HttpStatus.UNPROCESSABLE_ENTITY)
        except AdminFormError as e:
            return req.res.json(
                {
                    "message": "Invalid record data.",
                    "status": "error",
                    "details": e.errors,
                }
            ).status(HttpStatus.UNPROCESSABLE_ENTITY)

        except AdminRecordNotFound:
            return req.res.json(
                {
                    "message": "Record not found.",
                    "status": "error",
                }
            ).status(HttpStatus.NOT_FOUND)

        except (AdminUnknownDatabaseException, AdminUnknownModelException):
            raise
        except Exception as e:
            if isinstance(e, DBAPIError) and (answer := constraint_answer(e, model)):
                status, body = answer
                return req.res.json(body).status(status)
            self.app.logger.exception(e)
            return req.res.json(
                {
                    "message": (
                        f"Failed to update record in database {db_name} "
                        f"and table {model_name} with PK {pk_values_str}"
                    ),
                    "status": "error",
                }
            ).status(HttpStatus.INTERNAL_SERVER_ERROR)

    async def find_record(
        self,
        session: Any,
        model: Type[DeclarativeBaseModel],
        pk_values: dict[str, str],
    ) -> Optional[DeclarativeBaseModel]:
        """
        The record with the key from the URL, converted to the key columns'
        types (PostgreSQL does not compare "5" with an integer), or None when
        the key does not name the model's key columns or does not fit them.
        """
        key = primary_key_values(model, pk_values)
        if key is None:
            return None
        return await model.query(session).filter_by(**key).first()

    async def error_page(
        self, req: Request, status: HttpStatus, title: str, message: str
    ) -> Response:
        """
        The Admin error page. It extends the Admin layout, so it needs the
        interface's template context (language, menus, URLs).
        """
        return (
            await req.res.html(
                "_admin/error.html",
                {
                    **self.admin_interface.context_variables,
                    "error_title": title,
                    "error_message": message,
                    "error_status": None,
                    "status_code": status,
                    "error_details": None,
                },
            )
        ).status(status)

    def path_pairs_to_dict(self, value: str) -> dict[str, str]:
        """
        Converts a slash-separated key/value path into a dictionary.

        Example:
            "name1/value1/name2/value2"

        Returns:
            {
                "name1": "value1",
                "name2": "value2",
            }
        """
        value = value.strip("/")

        if not value:
            return {}

        parts = value.split("/")

        if len(parts) % 2 != 0:
            # Not a key of any record.
            raise AdminRecordNotFound("", "")

        return {parts[i]: parts[i + 1] for i in range(0, len(parts), 2)}

    def get_db(self, db_name: str) -> SqlDatabase:
        """
        The database Admin shows under ``db_name``. Only databases Admin
        shows count (marked with ``@admin_database`` or with an exposed
        model), so a name from the URL can never select another extension of
        the application.
        """
        for entry in self.admin_interface.databases_menu:
            if entry["db_name"] == db_name:
                return cast(SqlDatabase, entry["extension"])
        raise AdminUnknownDatabaseException(db_name)

    def get_model(
        self,
        model_name: str,
        db_name: str,
    ) -> Type[DeclarativeBaseModel]:
        """
        Gets a model the database exposes (``Meta.expose_in_admin``) by
        model name and database name.
        """
        for model in exposed_models(self.get_db(db_name)):
            if model.__name__.lower() == model_name.lower():
                # A model imported after the startup is checked here.
                self.admin_interface.check_model(model)
                return model

        raise AdminUnknownModelException(model_name, db_name)

    def get_admin_table_columns(
        self,
        model: Type[DeclarativeBaseModel],
    ) -> list[dict[str, str]]:
        """
        Returns table columns for the admin list view.

        Uses:
        - model.Meta.exclude_from_table
        - model.Meta.table_fields_order
        - model.Meta.custom_labels

        If table_fields_order is empty, the SQLAlchemy mapper column order
        is preserved.
        """
        mapper = inspect(model)

        model_columns: list[str] = list(mapper.columns.keys())

        excluded_columns = set(model.exclude_from_table())
        labels_map = model.form_labels_map()
        preferred_order = model.table_fields_order()

        visible_columns = [
            column_name
            for column_name in model_columns
            if column_name not in excluded_columns
        ]

        ordered_columns = self.order_field_names(
            available_field_names=visible_columns,
            preferred_order=preferred_order,
        )

        return [
            {
                "name": column_name,
                "label": self.get_field_label(
                    column_name,
                    labels_map,
                ),
            }
            for column_name in ordered_columns
        ]

    def get_admin_view_fields(
        self,
        model: Type[DeclarativeBaseModel],
    ) -> list[dict[str, str]]:
        """
        Returns readonly view-field metadata.

        Uses:
        - model.Meta.exclude_from_table
        - model.Meta.table_fields_order
        - model.Meta.custom_labels

        The readonly view dialog follows the same field visibility and ordering
        as the records table.
        """
        mapper = inspect(model)

        model_columns: list[str] = list(mapper.columns.keys())

        excluded_columns = set(model.exclude_from_table())
        labels_map = model.form_labels_map()
        preferred_order = model.table_fields_order()

        visible_columns = [
            column_name
            for column_name in model_columns
            if column_name not in excluded_columns
        ]

        ordered_columns = self.order_field_names(
            available_field_names=visible_columns,
            preferred_order=preferred_order,
        )

        return [
            {
                "name": column_name,
                "label": self.get_field_label(
                    column_name,
                    labels_map,
                ),
            }
            for column_name in ordered_columns
        ]

    def get_admin_create_form_fields(
        self,
        model: Type[DeclarativeBaseModel],
    ) -> list[dict[str, Any]]:
        """
        Returns create-form field metadata for the admin create dialog.

        Uses:
        - model.Meta.exclude_from_create_form
        - model.Meta.form_fields_order
        - model.Meta.custom_labels
        - model.Meta.custom_form_fields
        - model.Meta.add_to_form

        Primary keys are always excluded because they are usually generated
        by the database.
        """
        mapper = inspect(model)

        excluded_fields = set(model.exclude_from_create_form())
        excluded_fields.update(
            pk_name for pk_name in (model.primary_key_names() or []) if pk_name
        )

        labels_map = model.form_labels_map()
        preferred_order = model.form_fields_order()
        custom_form_fields = model.custom_form_fields()
        additional_fields = model.add_to_form()

        fields: dict[str, dict[str, Any]] = {}

        for field_name, column in mapper.columns.items():
            if field_name in excluded_fields:
                continue

            fields[field_name] = {
                "name": field_name,
                "label": self.get_field_label(field_name, labels_map),
                "input_type": self.get_input_type_for_column(column),
                "required": self.is_required_column(column),
                "custom_field": custom_form_fields.get(field_name),
                "choices": self.get_column_choices(column),
                "is_column": True,
            }

        for field_name, field_type in additional_fields.items():
            if field_name in excluded_fields:
                continue

            fields[field_name] = {
                "name": field_name,
                "label": self.get_field_label(field_name, labels_map),
                "input_type": self.get_input_type_for_python_type(field_type),
                "required": False,
                "custom_field": custom_form_fields.get(field_name),
                "choices": self.get_python_type_choices(field_type),
                "is_column": False,
            }

        ordered_field_names = self.order_field_names(
            available_field_names=list(fields.keys()),
            preferred_order=preferred_order,
        )

        return [fields[field_name] for field_name in ordered_field_names]

    def get_admin_update_form_fields(
        self,
        model: Type[DeclarativeBaseModel],
    ) -> list[dict[str, Any]]:
        """
        Returns update-form field metadata for the admin update dialog.

        Uses:
        - model.Meta.exclude_from_update_form
        - model.Meta.form_fields_order
        - model.Meta.custom_labels
        - model.Meta.custom_form_fields
        - model.Meta.add_to_form

        Primary keys are always excluded because they identify the record
        and should not be edited through the form.
        """
        mapper = inspect(model)

        excluded_fields = set(model.exclude_from_update_form())
        excluded_fields.update(
            pk_name for pk_name in (model.primary_key_names() or []) if pk_name
        )

        labels_map = model.form_labels_map()
        preferred_order = model.form_fields_order()
        custom_form_fields = model.custom_form_fields()
        additional_fields = model.add_to_form()

        fields: dict[str, dict[str, Any]] = {}

        for field_name, column in mapper.columns.items():
            if field_name in excluded_fields:
                continue

            fields[field_name] = {
                "name": field_name,
                "label": self.get_field_label(field_name, labels_map),
                "input_type": self.get_input_type_for_column(column),
                "required": self.is_required_column(column),
                "custom_field": custom_form_fields.get(field_name),
                "choices": self.get_column_choices(column),
                "is_column": True,
            }

        for field_name, field_type in additional_fields.items():
            if field_name in excluded_fields:
                continue

            fields[field_name] = {
                "name": field_name,
                "label": self.get_field_label(field_name, labels_map),
                "input_type": self.get_input_type_for_python_type(field_type),
                "required": False,
                "custom_field": custom_form_fields.get(field_name),
                "choices": self.get_python_type_choices(field_type),
                "is_column": False,
            }

        ordered_field_names = self.order_field_names(
            available_field_names=list(fields.keys()),
            preferred_order=preferred_order,
        )

        return [fields[field_name] for field_name in ordered_field_names]

    def serialize_record(
        self,
        record: DeclarativeBaseModel,
        model: Type[DeclarativeBaseModel],
    ) -> dict[str, Any]:
        """
        Serializes all mapped SQLAlchemy columns.

        This is intentionally not filtered by exclude_from_table because update
        dialogs may need values for fields that are not displayed in the table.
        """
        mapper = inspect(model)
        data: dict[str, Any] = {}

        for name in mapper.columns.keys():
            value = getattr(record, name)

            if isinstance(value, datetime):
                data[name] = value.isoformat()
            elif isinstance(value, date):
                data[name] = value.isoformat()
            elif isinstance(value, Decimal):
                data[name] = str(value)
            elif isinstance(value, Enum):
                data[name] = value.value
            else:
                data[name] = value

        return data

    def serialize_record_view_fields(
        self,
        serialized_record: dict[str, Any],
        model: Type[DeclarativeBaseModel],
    ) -> list[dict[str, Any]]:
        """
        Serializes a record into ordered/labeled readonly fields for the view dialog.

        Uses:
        - model.Meta.exclude_from_table
        - model.Meta.table_fields_order
        - model.Meta.custom_labels
        """
        view_fields = self.get_admin_view_fields(model)

        return [
            {
                "name": field["name"],
                "label": field["label"],
                "value": serialized_record.get(field["name"]),
            }
            for field in view_fields
        ]

    def apply_meta_table_ordering(
        self,
        query: Any,
        model: Type[DeclarativeBaseModel],
    ) -> Any:
        """
        Applies model.Meta.order_table_by to the records query.

        Supports:
        - "created_at"  -> ascending
        - "-created_at" -> descending

        Unknown field names are ignored. The primary key comes last: without
        it, a database may return records without an order, or with equal
        values, differently for each page (PostgreSQL moves updated rows).
        """
        order_fields = model.order_table_by()
        order_expressions: list[Any] = []
        ordered: set[str] = set()

        for field_name in order_fields:
            descending = field_name.startswith("-")
            clean_field_name = field_name[1:] if descending else field_name

            if not hasattr(model, clean_field_name):
                continue

            column = getattr(model, clean_field_name)
            ordered.add(clean_field_name)

            if descending:
                order_expressions.append(desc(column))
            else:
                order_expressions.append(asc(column))

        mapper = inspect(model)
        for key_column in mapper.primary_key:
            name = mapper.get_property_by_column(key_column).key
            if name not in ordered:
                order_expressions.append(asc(getattr(model, name)))

        return query.order_by(*order_expressions)

    def order_field_names(
        self,
        available_field_names: list[str],
        preferred_order: list[str],
    ) -> list[str]:
        """
        Orders fields using preferred_order first, then appends the remaining fields.

        If preferred_order is empty, the original available_field_names order is
        preserved.
        """
        ordered_field_names: list[str] = []

        for field_name in preferred_order:
            if (
                field_name in available_field_names
                and field_name not in ordered_field_names
            ):
                ordered_field_names.append(field_name)

        for field_name in available_field_names:
            if field_name not in ordered_field_names:
                ordered_field_names.append(field_name)

        return ordered_field_names

    def get_field_label(
        self,
        field_name: str,
        labels_map: dict[str, str],
    ) -> str:
        """
        Returns a human-readable label for a model/admin field.
        """
        return labels_map.get(
            field_name,
            field_name.replace("_", " ").title(),
        )

    def is_required_column(self, column: Any) -> bool:
        """
        Determines whether a column should be marked as required in the create form.
        """
        if column.primary_key and column.autoincrement:
            return False

        if column.nullable:
            return False

        if column.default is not None:
            return False

        if column.server_default is not None:
            return False

        return True

    def get_input_type_for_column(self, column: Any) -> str:
        """
        Maps SQLAlchemy column types to admin form input types.
        """
        column_type = column.type

        if isinstance(column_type, Boolean):
            return "checkbox"

        if isinstance(column_type, Integer):
            return "number"

        if isinstance(column_type, Float) or isinstance(column_type, Numeric):
            return "number-decimal"

        if isinstance(column_type, DateTime):
            return "datetime-local"

        if isinstance(column_type, Date):
            return "date"

        if isinstance(column_type, Text):
            return "textarea"

        if isinstance(column_type, SqlEnum):
            return "select"

        if isinstance(column_type, String):
            return "text"

        try:
            if is_json_type(column_type.python_type):
                return "json"
        except NotImplementedError:
            pass

        return "text"

    def get_input_type_for_python_type(self, python_type: type[Any]) -> str:
        """
        Maps Python types from Meta.add_to_form to admin form input types.
        """
        if python_type is bool:
            return "checkbox"

        if python_type is int:
            return "number"

        if python_type is float or python_type is Decimal:
            return "number-decimal"

        if python_type is date:
            return "date"

        if python_type is datetime:
            return "datetime-local"

        if isinstance(python_type, type) and issubclass(python_type, Enum):
            return "select"

        if is_json_type(python_type):
            return "json"

        return "text"

    def get_column_choices(self, column: Any) -> list[dict[str, str]]:
        """
        Extracts select choices from SQLAlchemy Enum columns.
        """
        column_type = column.type

        if not isinstance(column_type, SqlEnum):
            return []

        return [
            {
                "value": str(value),
                "label": str(value).replace("_", " ").title(),
            }
            for value in column_type.enums
        ]

    def get_python_type_choices(
        self,
        python_type: type[Any],
    ) -> list[dict[str, str]]:
        """
        Extracts select choices from Python Enum types used in Meta.add_to_form.
        """
        if not isinstance(python_type, type):
            return []

        if not issubclass(python_type, Enum):
            return []

        return [
            {
                "value": str(choice.value),
                "label": choice.name.replace("_", " ").title(),
            }
            for choice in python_type
        ]

    def render_custom_form_field(
        self, field: dict[str, Any], form: str = "create"
    ) -> str:
        """
        Renders a custom form field, if the field defines one. ``form`` names
        the dialog ("create" or "update") and gives the element its own id.

        This method supports a few common render APIs:
        - field.render(field_metadata)
        - field.markup(field_metadata)
        - field.html(field_metadata)
        """
        custom_field = field.get("custom_field")

        if custom_field is None:
            return ""

        field = {**field, "form": form}

        if hasattr(custom_field, "render"):
            return str(custom_field.render(field))

        if hasattr(custom_field, "markup"):
            return str(custom_field.markup(field))

        if hasattr(custom_field, "html"):
            return str(custom_field.html(field))

        return ""

    def get_record_value(
        self,
        record: DeclarativeBaseModel,
        column_name: str,
    ) -> Any:
        """
        Safely gets a value from an ORM record.
        """
        value = getattr(record, column_name, "")

        if value is None:
            return ""

        return value

    def get_record_primary_key_value(
        self,
        record: DeclarativeBaseModel,
        model: Type[DeclarativeBaseModel],
    ) -> str:
        """
        Returns a string representation of the primary key value.

        Supports single-column and composite primary keys.
        """
        pk_names = model.primary_key_names() or []

        values = [
            f"{pk_name}/{str(getattr(record, pk_name))}"
            for pk_name in pk_names
            if pk_name is not None
        ]

        return "/".join(values)
