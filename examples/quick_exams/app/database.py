from patera.admin import admin_database
from patera.database.sql import SqlDatabase, SqlDatabaseManager
from patera.migrate import Migrate


@admin_database
class ExamsDb(SqlDatabase, Migrate):
    __db_name__ = "exams"


class Databases(SqlDatabaseManager):
    databases = [ExamsDb]
