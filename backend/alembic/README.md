# Alembic Migrations

This directory is the PostgreSQL + TimescaleDB migration home for `DB-002`.

Alembic reads the target database URL from:

1. `ALEMBIC_DATABASE_URL`
2. `POSTGRES_DSN`
3. `DATABASE_URL`

The current DuckDB schema is not auto-translated here. Production tables should be introduced in small reviewed revisions that follow `MIGRATE-001`.

