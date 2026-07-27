from __future__ import annotations

import importlib.util
import os
from pathlib import Path
from typing import Any

import pytest
import sqlalchemy as sa

from src.infrastructure.postgres import get_engine


pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        not os.environ.get("TEST_DATABASE_URL"),
        reason="migration 107 PostgreSQL equivalence requires disposable TEST_DATABASE_URL",
    ),
]
ROOT = Path(__file__).resolve().parents[1]


def _load_migration() -> Any:
    path = ROOT / "alembic/versions/20260719_107_report_dual_table_reconcile.py"
    spec = importlib.util.spec_from_file_location("migration_107_pg", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_migration_107_real_postgres_matches_named_sqlite_equivalence(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    migration = _load_migration()
    engine = get_engine()
    with engine.connect() as connection:
        transaction = connection.begin()
        try:
            schema_statements = (
                """
                    CREATE TEMP TABLE app_users (id BIGINT PRIMARY KEY);
                """,
                """
                    CREATE TEMP TABLE investment_accounts (
                        id BIGINT PRIMARY KEY,
                        legacy_account_id BIGINT,
                        user_id BIGINT NOT NULL
                    );
                """,
                """
                    CREATE TEMP TABLE reports (
                        id BIGINT PRIMARY KEY,
                        user_id BIGINT,
                        account_id BIGINT,
                        report_type TEXT NOT NULL,
                        title TEXT NOT NULL,
                        content_markdown TEXT,
                        file_path TEXT,
                        status TEXT NOT NULL,
                        generated_at TIMESTAMPTZ NOT NULL,
                        subject_ts_code TEXT,
                        sections JSONB,
                        citations JSONB,
                        confidence DOUBLE PRECISION,
                        model TEXT,
                        audit_id TEXT,
                        external_audit_id TEXT,
                        missing_sections JSONB,
                        retracted_at TIMESTAMPTZ,
                        retracted_reason TEXT,
                        updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
                    );
                """,
                """
                    CREATE TEMP TABLE report_documents (
                        id BIGSERIAL PRIMARY KEY,
                        legacy_report_id BIGINT,
                        user_id BIGINT NOT NULL,
                        account_id BIGINT,
                        report_type TEXT NOT NULL,
                        title TEXT NOT NULL,
                        content_markdown TEXT,
                        object_path TEXT,
                        status TEXT NOT NULL,
                        generated_at TIMESTAMPTZ NOT NULL,
                        created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
                        updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
                        subject_ts_code TEXT,
                        sections JSONB,
                        citations JSONB,
                        confidence DOUBLE PRECISION,
                        model TEXT,
                        audit_id TEXT,
                        external_audit_id TEXT,
                        missing_sections JSONB,
                        retracted_at TIMESTAMPTZ,
                        retracted_reason TEXT
                    );
                """,
                """
                    CREATE UNIQUE INDEX uq_report_documents_legacy
                    ON report_documents (legacy_report_id)
                    WHERE legacy_report_id IS NOT NULL;
                """,
            )
            for statement in schema_statements:
                connection.execute(sa.text(statement))
            connection.execute(sa.text("INSERT INTO app_users (id) VALUES (7)"))
            connection.execute(
                sa.text(
                    "INSERT INTO investment_accounts "
                    "(id, legacy_account_id, user_id) VALUES (501, 9001, 7)"
                )
            )
            connection.execute(
                sa.text(
                    """
                    INSERT INTO reports (
                        id, user_id, account_id, report_type, title,
                        content_markdown, file_path, status, generated_at,
                        subject_ts_code, sections, citations, confidence,
                        model, audit_id, missing_sections
                    ) VALUES (
                        200, 7, 9001, 'stock_analysis', 'report', '# report',
                        'reports/200.md', 'READY', now(), '000001.SZ',
                        '[]'::jsonb, '[]'::jsonb, 0.8, 'model', 'audit',
                        '[]'::jsonb
                    )
                    """
                )
            )
            connection.execute(
                sa.text(
                    """
                    INSERT INTO report_documents (
                        id, legacy_report_id, user_id, report_type, title,
                        status, generated_at
                    ) VALUES (
                        31, 999, 7, 'stock_analysis', 'invalid', 'READY', now()
                    )
                    """
                )
            )

            monkeypatch.setattr(migration.op, "get_bind", lambda: connection)
            monkeypatch.setattr(
                migration.op,
                "execute",
                lambda sql: connection.execute(sa.text(str(sql))),
            )
            migration.upgrade()
            first = connection.execute(
                sa.text(
                    "SELECT id, legacy_report_id, user_id, account_id "
                    "FROM report_documents ORDER BY id"
                )
            ).all()
            migration.upgrade()
            second = connection.execute(
                sa.text(
                    "SELECT id, legacy_report_id, user_id, account_id "
                    "FROM report_documents ORDER BY id"
                )
            ).all()

            assert first == second
            assert first[0][1] is None
            assert first[1][1:] == (200, 7, 501)
        finally:
            transaction.rollback()
