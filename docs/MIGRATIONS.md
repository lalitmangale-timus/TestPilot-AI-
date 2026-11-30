# Database and migration notes

* Migrations live in `migrations/` (Alembic). The database URL always comes from `TESTPILOT_DATABASE_URL`
  (`migrations/env.py`); `alembic.ini` contains no URL.
* The API and worker run `upgrade head` on startup when `TESTPILOT_AUTO_MIGRATE=true` (default). For controlled
  production rollouts set it to `false` and run `python -m app.database.migrate` as a release step.
* SQLite uses batch mode (`render_as_batch`) so ALTERs work. Foreign keys and WAL are enabled per connection.
* Verified: `upgrade head`, `alembic check` (no drift), `downgrade base` and `upgrade head` again on SQLite and on
  PostgreSQL 17 (see IMPLEMENTATION_STATUS.md).

## Migrating from the original POC

The POC had no database. Nothing needs converting: on first start the schema is created, the first registered user
becomes the organization administrator, and the original `/api/scan` endpoint and page (`/legacy`) keep working.

## Creating a migration

```powershell
$env:TESTPILOT_DATABASE_URL="sqlite:///C:/Temp/tp_autogen.db"   # a scratch DB at the current head
.\.venv\Scripts\alembic.exe upgrade head
.\.venv\Scripts\alembic.exe revision --autogenerate -m "describe change"
.\.venv\Scripts\alembic.exe check
```

Review generated files before committing. Migrations must be non-destructive by default: add nullable columns or
columns with server defaults, back-fill in a separate step, and never drop data without an explicit, documented step.

## SQLite → PostgreSQL

Point `TESTPILOT_DATABASE_URL` at PostgreSQL (`postgresql+psycopg://user:pass@host:5432/db`) and start the app; the
schema is created by migrations. Data copy from an existing SQLite file is not automated; for a fresh production
deployment start empty. Evidence files under `storage/evidence` must be copied to the new `TESTPILOT_STORAGE_DIR`
together with any data you migrate.
