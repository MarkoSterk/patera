# SQL migrations

Install `patera-migrate`. Use its mixin on a managed database:

```python
from typing import TYPE_CHECKING

from patera.database.sql import SqlDatabase
from patera.migrate import Migrate

if TYPE_CHECKING:
    from app import App


class NotesDb(SqlDatabase["App"], Migrate["App"]):
    __db_name__ = "notes"
```

Keep the database manager registration. The mixin supplies Pyway integration and
CLI commands. Configure `MIGRATE_CLI_NAME` (default `migrate`) and
`MIGRATE_DATABASE_MIGRATION_DIR` (default `migrations`, relative to application
root) on the database settings, in Python or with variables such as
`PATERA_NOTES_DB__MIGRATE_TABLE`. Multiple databases need unique CLI aliases.

Write reviewed SQL files, e.g. `V1_0__create_notes.sql`; the version needs at
least two numbers. Defaults are prefix `V`, separator `__`, suffix `.sql`. Write
the SQL for the database that is deployed: SQLite and PostgreSQL differ in key
and date/time columns. Patera does not generate migration SQL from model
diffs. Use `patera cli --list` to inspect the installed migration commands, then
run the appropriate info/validate/migrate command against the intended database.
Do not rewrite applied migrations to resolve checksum mismatches; add a new
migration and test both a fresh database and an upgrade path.

Directory creation occurs during construction. Make migration resources available
in deployments and keep schema changes an explicit operational step. The CLI
uses its own resource boundary; it does not start ASGI lifespan automatically.

Sources: tutorial chapter 9; architecture chapter 16.
