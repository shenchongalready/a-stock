"""REPORT-DUAL-TABLE-UNIFY: linked user reports are one atomic aggregate."""

from __future__ import annotations

import importlib.util
import re
from contextlib import contextmanager
from copy import deepcopy
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import pytest
import sqlalchemy as sa
from alembic.config import Config
from alembic.script import ScriptDirectory

from src.services.account import account_report_service
from src.services.report import report_service


pytestmark = pytest.mark.unit

_ROOT = Path(__file__).resolve().parents[2]
_MISSING = object()


class _Result:
    def __init__(self, row: dict[str, Any] | None = None, *, scalar: Any = _MISSING):
        self.row = row
        self.scalar = scalar

    def mappings(self) -> _Result:
        return self

    def one(self) -> dict[str, Any]:
        if self.row is None:
            raise RuntimeError("expected one row")
        return self.row

    def one_or_none(self) -> dict[str, Any] | None:
        return self.row

    def scalar_one_or_none(self) -> Any:
        if self.scalar is not _MISSING:
            return self.scalar
        return None if self.row is None else self.row.get("id")


class _MemoryDb:
    def __init__(self) -> None:
        self.reports: dict[int, dict[str, Any]] = {}
        self.documents: dict[int, dict[str, Any]] = {}
        self.accounts: list[dict[str, Any]] = []
        self.next_report_id = 1
        self.next_document_id = 101
        self.sql: list[str] = []
        self.events: list[str] = []
        self.transaction_count = 0
        self.fail_document_insert = False
        self.fail_commit = False

    def execute(self, statement: Any, params: dict[str, Any]) -> _Result:
        sql = str(statement)
        self.sql.append(sql)
        if "INSERT INTO reports" in sql:
            report_id = self.next_report_id
            self.next_report_id += 1
            row = {
                **dict(params),
                "id": report_id,
                "generated_at": datetime(2026, 7, 19, 9, 0, tzinfo=timezone.utc),
                "created_at": datetime(2026, 7, 19, 9, 0, tzinfo=timezone.utc),
                "updated_at": datetime(2026, 7, 19, 9, 0, tzinfo=timezone.utc),
                "retracted_at": None,
                "retracted_reason": None,
            }
            self.reports[report_id] = row
            return _Result(dict(row))
        if "UPDATE reports" in sql and "SET file_path" in sql:
            row = self.reports.get(int(params["report_id"]))
            if row is None or row.get("user_id") != params.get("user_id"):
                return _Result(None)
            row["file_path"] = params["file_path"]
            return _Result(dict(row))
        if "SELECT id FROM investment_accounts" in sql:
            candidates = [
                account
                for account in self.accounts
                if account["user_id"] == params["user_id"]
                and (
                    account["id"] == params["account_id"]
                    or account.get("legacy_account_id") == params["account_id"]
                )
            ]
            candidates.sort(key=lambda item: (item["id"] != params["account_id"], item["id"]))
            return _Result(scalar=candidates[0]["id"] if candidates else None)
        if "INSERT INTO report_documents" in sql:
            if self.fail_document_insert:
                raise RuntimeError("simulated document insert failure")
            document_id = self.next_document_id
            self.next_document_id += 1
            row = {
                **dict(params),
                "id": document_id,
                "object_path": params.get("object_path"),
                "created_at": datetime(2026, 7, 19, 9, 0, tzinfo=timezone.utc),
                "updated_at": datetime(2026, 7, 19, 9, 0, tzinfo=timezone.utc),
                "retracted_at": None,
                "retracted_reason": None,
            }
            self.documents[document_id] = row
            return _Result({"id": document_id})
        if "UPDATE report_documents" in sql:
            row = self.documents.get(int(params["report_id"]))
            if row is None or row["user_id"] != params["user_id"]:
                return _Result(None)
            row["status"] = params["status"]
            if params["is_retracted"]:
                row["retracted_at"] = "2026-07-19T18:30:00+08:00"
            returned = {**row, "file_path": row.get("object_path")}
            return _Result(returned)
        if "UPDATE reports" in sql and "SET status" in sql:
            row = self.reports.get(int(params["legacy_report_id"]))
            if row is None or row["user_id"] != params["user_id"]:
                return _Result(scalar=None)
            row["status"] = params["status"]
            if params["is_retracted"]:
                row["retracted_at"] = params["retracted_at"]
                row["retracted_reason"] = params["retracted_reason"]
            return _Result(scalar=row["id"])
        raise AssertionError(f"unexpected SQL: {sql}")


def _install_transaction(monkeypatch: pytest.MonkeyPatch, db: _MemoryDb) -> None:
    @contextmanager
    def fake_session_scope():
        db.transaction_count += 1
        reports_before = deepcopy(db.reports)
        documents_before = deepcopy(db.documents)
        try:
            yield db
            if db.fail_commit:
                raise RuntimeError("simulated commit failure")
            db.events.append("commit")
        except Exception:
            db.reports = reports_before
            db.documents = documents_before
            db.events.append("rollback")
            raise

    monkeypatch.setattr(report_service, "session_scope", fake_session_scope)
    monkeypatch.setattr(account_report_service, "session_scope", fake_session_scope)


def _install_side_effect_spies(monkeypatch: pytest.MonkeyPatch, db: _MemoryDb) -> list[str]:
    from src.services import action_queue_producers, watchlist_stage_service

    calls: list[str] = []

    def register_objects(**_kwargs: Any) -> list[dict[str, Any]]:
        assert db.events and db.events[-1] == "commit"
        calls.append("objects")
        return [{"id": 701, "object_type": "report_markdown"}]

    def produce_report_done(_record: dict[str, Any]) -> None:
        assert db.events and db.events[-1] == "commit"
        calls.append("report_done")

    def advance_stage(*_args: Any, **_kwargs: Any) -> None:
        assert db.events and db.events[-1] == "commit"
        calls.append("watchlist_stage")

    monkeypatch.setattr(report_service, "_register_report_objects", register_objects)
    monkeypatch.setattr(action_queue_producers, "produce_report_done", produce_report_done)
    monkeypatch.setattr(watchlist_stage_service, "advance_stage_safely", advance_stage)
    return calls


def _document(
    *,
    document_id: int = 21,
    user_id: int = 7,
    legacy_report_id: int | None = 11,
    status: str = "READY",
) -> dict[str, Any]:
    return {
        "id": document_id,
        "legacy_report_id": legacy_report_id,
        "user_id": user_id,
        "account_id": 501,
        "report_type": "stock_analysis",
        "title": "linked report",
        "content_markdown": "# body",
        "object_path": "reports/stock/u7/r11/linked.md",
        "status": status,
        "generated_at": "2026-07-19T09:00:00+08:00",
        "created_at": "2026-07-19T09:00:00+08:00",
        "updated_at": "2026-07-19T09:00:00+08:00",
        "subject_ts_code": "000001.SZ",
        "sections": "[]",
        "citations": "[]",
        "confidence": 0.8,
        "model": "test",
        "audit_id": "audit-1",
        "external_audit_id": None,
        "missing_sections": "[]",
        "retracted_at": "existing-at",
        "retracted_reason": "existing-reason",
    }


def _ledger(*, report_id: int = 11, user_id: int = 7, status: str = "READY") -> dict[str, Any]:
    return {
        "id": report_id,
        "user_id": user_id,
        "status": status,
        "retracted_at": "existing-at",
        "retracted_reason": "existing-reason",
    }


def test_user_report_creates_linked_rows_in_one_transaction_then_runs_side_effects(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db = _MemoryDb()
    db.accounts.append({"id": 501, "legacy_account_id": 9001, "user_id": 7})
    _install_transaction(monkeypatch, db)
    side_effects = _install_side_effect_spies(monkeypatch, db)
    monkeypatch.setattr(report_service, "REPORTS_ROOT", tmp_path / "reports")

    record = report_service.save_report(
        report_type="stock_analysis",
        title="atomic report",
        content_markdown="# atomic",
        user_id=7,
        account_id=9001,
        subject_ts_code="000001.SZ",
        status="READY",
    )

    assert db.transaction_count == 1
    assert len(db.reports) == len(db.documents) == 1
    report = next(iter(db.reports.values()))
    document = next(iter(db.documents.values()))
    assert document["legacy_report_id"] == report["id"] == record["id"]
    assert document["id"] == record["report_document_id"]
    assert report["account_id"] == 9001 and document["account_id"] == 501
    assert report["status"] == document["status"] == "READY"
    assert document["object_path"] == report["file_path"]
    assert side_effects == ["objects", "report_done", "watchlist_stage"]
    assert record["object_assets"] == [{"id": 701, "object_type": "report_markdown"}]
    document_sql = next(sql for sql in db.sql if "INSERT INTO report_documents" in sql)
    assert "WHERE report_documents.user_id = EXCLUDED.user_id" in document_sql


@pytest.mark.parametrize(
    ("failure_kind", "message"),
    [
        ("document", "simulated document insert failure"),
        ("commit", "simulated commit failure"),
    ],
)
def test_document_or_commit_failure_rolls_back_both_tables_files_and_side_effects(
    failure_kind: str,
    message: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    db = _MemoryDb()
    db.fail_document_insert = failure_kind == "document"
    db.fail_commit = failure_kind == "commit"
    _install_transaction(monkeypatch, db)
    side_effects = _install_side_effect_spies(monkeypatch, db)
    monkeypatch.setattr(report_service, "REPORTS_ROOT", tmp_path / "reports")
    unrelated = tmp_path / "reports" / "keep.md"
    unrelated.parent.mkdir(parents=True)
    unrelated.write_text("keep", encoding="utf-8")

    with pytest.raises(RuntimeError, match=message):
        report_service.save_report(
            report_type="stock_analysis",
            title="must rollback",
            content_markdown="# transient",
            user_id=7,
            subject_ts_code="000001.SZ",
            write_html=True,
        )

    assert db.reports == {} and db.documents == {}
    assert db.events == ["rollback"]
    assert side_effects == []
    assert unrelated.read_text(encoding="utf-8") == "keep"
    assert not list((tmp_path / "reports").rglob("*.tmp"))
    assert not list((tmp_path / "reports").rglob("must_rollback.*"))


def test_system_report_remains_reports_only(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    db = _MemoryDb()
    _install_transaction(monkeypatch, db)
    side_effects = _install_side_effect_spies(monkeypatch, db)
    monkeypatch.setattr(report_service, "REPORTS_ROOT", tmp_path / "reports")

    record = report_service.save_report(
        report_type="premarket",
        title="system report",
        content_markdown="# system",
        user_id=None,
        write_html=False,
    )

    assert len(db.reports) == 1 and db.documents == {}
    assert "report_document_id" not in record
    assert not any("report_documents" in sql for sql in db.sql)
    assert side_effects == ["objects", "report_done"]


def test_archived_and_retracted_statuses_are_atomic_and_mirrored(monkeypatch: pytest.MonkeyPatch) -> None:
    db = _MemoryDb()
    db.reports[11] = _ledger()
    db.documents[21] = _document()
    _install_transaction(monkeypatch, db)

    archived = account_report_service.mark_user_report_status(7, 21, "ARCHIVED")
    assert archived is not None and archived["status"] == "ARCHIVED"
    assert db.documents[21]["status"] == db.reports[11]["status"] == "ARCHIVED"
    assert db.documents[21]["retracted_at"] == db.reports[11]["retracted_at"] == "existing-at"
    assert db.documents[21]["retracted_reason"] == db.reports[11]["retracted_reason"] == "existing-reason"

    retracted = account_report_service.mark_user_report_status(7, 21, "RETRACTED")
    assert retracted is not None and retracted["status"] == "RETRACTED"
    assert retracted["content_markdown"] is None and retracted["file_path"] is None
    assert db.documents[21]["status"] == db.reports[11]["status"] == "RETRACTED"
    assert db.documents[21]["retracted_at"] == db.reports[11]["retracted_at"]
    assert db.documents[21]["retracted_reason"] == db.reports[11]["retracted_reason"]


def test_pure_document_status_changes_without_creating_or_updating_report(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    db = _MemoryDb()
    db.documents[21] = _document(legacy_report_id=None)
    _install_transaction(monkeypatch, db)

    result = account_report_service.mark_user_report_status(7, 21, "ARCHIVED")

    assert result is not None and result["status"] == "ARCHIVED"
    assert db.reports == {}
    assert sum("UPDATE reports" in sql for sql in db.sql) == 0


def test_missing_linked_report_fails_loud_and_rolls_back_document(monkeypatch: pytest.MonkeyPatch) -> None:
    db = _MemoryDb()
    db.documents[21] = _document(legacy_report_id=999)
    original = deepcopy(db.documents)
    _install_transaction(monkeypatch, db)

    with pytest.raises(RuntimeError, match="linked report is missing"):
        account_report_service.mark_user_report_status(7, 21, "ARCHIVED")

    assert db.documents == original
    assert db.reports == {}
    assert db.events == ["rollback"]


def test_non_owner_status_change_returns_none_and_changes_neither_table(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    db = _MemoryDb()
    db.reports[11] = _ledger(user_id=8)
    db.documents[21] = _document(user_id=8)
    before = (deepcopy(db.reports), deepcopy(db.documents))
    _install_transaction(monkeypatch, db)

    assert account_report_service.mark_user_report_status(7, 21, "ARCHIVED") is None
    assert (db.reports, db.documents) == before
    assert sum("UPDATE reports" in sql for sql in db.sql) == 0


def _load_migration() -> Any:
    path = _ROOT / "alembic/versions/20260719_107_report_dual_table_reconcile.py"
    spec = importlib.util.spec_from_file_location("migration_107", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class _AssertionResult:
    def __init__(self, row: tuple[int] | None):
        self.row = row

    def first(self) -> tuple[int] | None:
        return self.row


class _AssertionBind:
    def __init__(self, row: tuple[int] | None, events: list[tuple[str, str]] | None = None):
        self.row = row
        self.sql = ""
        self.events = events

    def execute(self, statement: Any) -> _AssertionResult:
        self.sql = str(statement)
        if self.events is not None:
            self.events.append(("assert", self.sql))
        return _AssertionResult(self.row)


def test_migration_107_reconciles_only_valid_user_reports_and_is_idempotent(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    migration = _load_migration()
    events: list[tuple[str, str]] = []
    assertion = _AssertionBind(None, events)
    monkeypatch.setattr(migration.op, "get_bind", lambda: assertion)
    monkeypatch.setattr(migration.op, "execute", lambda sql: events.append(("write", str(sql))))

    migration.upgrade()

    assert migration.revision == "20260719_107"
    assert migration.down_revision == "20260719_106"
    assert [kind for kind, _sql in events] == ["write", "assert", "write", "write", "write", "write"]
    normalize_sql = events[0][1]
    insert_sql = events[2][1]
    align_sql = events[3][1]
    assert "UPDATE report_documents AS d" in normalize_sql
    assert "SET legacy_report_id = NULL" in normalize_sql
    assert "updated_at = now()" in normalize_sql
    assert "NOT EXISTS" in normalize_sql
    assert "r.id = d.legacy_report_id" in normalize_sql
    assert "r.user_id IS NOT NULL" in normalize_sql
    assert "r.user_id = d.user_id" in normalize_sql
    assert "JOIN app_users AS u" in insert_sql and "u.id = r.user_id" in insert_sql
    assert "ia.user_id = r.user_id" in insert_sql
    assert "ia.id = r.account_id" in insert_sql
    assert "ia.legacy_account_id = r.account_id" in insert_sql
    assert "WHERE r.user_id IS NOT NULL" in insert_sql
    assert "existing_document.legacy_report_id = r.id" in insert_sql
    assert "ON CONFLICT (legacy_report_id) WHERE legacy_report_id IS NOT NULL" in insert_sql
    assert "DO NOTHING" in insert_sql
    assert "d.legacy_report_id = r.id" in align_sql
    assert "d.user_id = r.user_id" in align_sql
    assert "r.user_id IS NOT NULL" in align_sql
    assert "IS DISTINCT FROM" in align_sql
    assert "status = d.status" in align_sql
    assert "retracted_at = d.retracted_at" in align_sql
    assert "retracted_reason = d.retracted_reason" in align_sql
    assert "updated_at = now()" in align_sql
    assert "d.legacy_report_id IS NOT NULL" in assertion.sql
    assert "r.id IS NULL" in assertion.sql
    all_sql = "\n".join(sql for _kind, sql in events)
    assert "DELETE" not in all_sql.upper()
    assert [sql for kind, sql in events if kind == "write"][-2:] == [
        "ANALYZE reports",
        "ANALYZE report_documents",
    ]


_SQLITE_SCHEMA = """
CREATE TABLE app_users (id INTEGER PRIMARY KEY);
CREATE TABLE investment_accounts (
    id INTEGER PRIMARY KEY,
    legacy_account_id INTEGER,
    user_id INTEGER NOT NULL
);
CREATE TABLE reports (
    id INTEGER PRIMARY KEY,
    user_id INTEGER,
    account_id INTEGER,
    report_type TEXT NOT NULL,
    title TEXT NOT NULL,
    content_markdown TEXT,
    file_path TEXT,
    status TEXT NOT NULL,
    generated_at TEXT NOT NULL,
    subject_ts_code TEXT,
    sections TEXT,
    citations TEXT,
    confidence REAL,
    model TEXT,
    audit_id TEXT,
    external_audit_id TEXT,
    missing_sections TEXT,
    retracted_at TEXT,
    retracted_reason TEXT,
    updated_at TEXT NOT NULL
);
CREATE TABLE report_documents (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    legacy_report_id INTEGER,
    user_id INTEGER NOT NULL,
    account_id INTEGER,
    report_type TEXT NOT NULL,
    title TEXT NOT NULL,
    content_markdown TEXT,
    object_path TEXT,
    status TEXT NOT NULL,
    generated_at TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT 'created-default',
    updated_at TEXT NOT NULL DEFAULT 'updated-default',
    subject_ts_code TEXT,
    sections TEXT,
    citations TEXT,
    confidence REAL,
    model TEXT,
    audit_id TEXT,
    external_audit_id TEXT,
    missing_sections TEXT,
    retracted_at TEXT,
    retracted_reason TEXT
);
CREATE UNIQUE INDEX uq_report_documents_legacy
ON report_documents(legacy_report_id)
WHERE legacy_report_id IS NOT NULL;
"""


def _execute_script(connection: Any, script: str) -> None:
    raw = connection.connection.driver_connection
    raw.executescript(script)


def _insert_report(connection: Any, *, report_id: int, user_id: int | None, account_id: int | None) -> None:
    connection.execute(
        sa.text(
            """
            INSERT INTO reports (
                id, user_id, account_id, report_type, title, content_markdown,
                file_path, status, generated_at, subject_ts_code, sections,
                citations, confidence, model, audit_id, external_audit_id,
                missing_sections, retracted_at, retracted_reason, updated_at
            ) VALUES (
                :id, :user_id, :account_id, 'stock_analysis', :title, :body,
                :path, 'READY', :generated_at, '000001.SZ', '[]',
                '[]', 0.8, 'model', :audit_id, NULL, '[]', NULL, NULL, :updated_at
            )
            """
        ),
        {
            "id": report_id,
            "user_id": user_id,
            "account_id": account_id,
            "title": f"report-{report_id}",
            "body": f"# report {report_id}",
            "path": f"reports/{report_id}.md",
            "generated_at": f"generated-{report_id}",
            "audit_id": f"audit-{report_id}",
            "updated_at": f"report-updated-{report_id}",
        },
    )


def _insert_document(
    connection: Any,
    *,
    document_id: int,
    legacy_report_id: int | None,
    user_id: int,
) -> None:
    connection.execute(
        sa.text(
            """
            INSERT INTO report_documents (
                id, legacy_report_id, user_id, account_id, report_type, title,
                content_markdown, object_path, status, generated_at, created_at,
                updated_at, subject_ts_code, sections, citations, confidence,
                model, audit_id, external_audit_id, missing_sections,
                retracted_at, retracted_reason
            ) VALUES (
                :id, :legacy_report_id, :user_id, :account_id, 'stock_analysis',
                :title, :body, :path, 'READY', :generated_at, :created_at,
                :updated_at, '000001.SZ', :sections, :citations, :confidence,
                :model, :audit_id, :external_audit_id, :missing_sections,
                :retracted_at, :retracted_reason
            )
            """
        ),
        {
            "id": document_id,
            "legacy_report_id": legacy_report_id,
            "user_id": user_id,
            "account_id": 700 + document_id,
            "title": f"document-{document_id}",
            "body": f"# authoritative document {document_id}",
            "path": f"documents/{document_id}.md",
            "generated_at": f"document-generated-{document_id}",
            "created_at": f"document-created-{document_id}",
            "updated_at": f"document-updated-{document_id}",
            "sections": f'[{document_id}]',
            "citations": f'[{document_id + 1}]',
            "confidence": document_id / 100,
            "model": f"model-{document_id}",
            "audit_id": f"document-audit-{document_id}",
            "external_audit_id": f"external-{document_id}",
            "missing_sections": f'["missing-{document_id}"]',
            "retracted_at": f"retracted-at-{document_id}",
            "retracted_reason": f"reason-{document_id}",
        },
    )


@contextmanager
def _migration_database():
    engine = sa.create_engine("sqlite+pysqlite:///:memory:")
    with engine.connect() as connection:
        raw = connection.connection.driver_connection
        raw.create_function("now", 0, lambda: "normalized-now")
        _execute_script(connection, _SQLITE_SCHEMA)
        connection.execute(sa.text("INSERT INTO app_users (id) VALUES (7), (8)"))
        connection.execute(
            sa.text(
                "INSERT INTO investment_accounts (id, legacy_account_id, user_id) "
                "VALUES "
                "(501, 9001, 7), "
                "(502, 9001, 8), "
                "(503, 501, 7), "
                "(504, 9001, 7), "
                "(505, 7777, 8)"
            )
        )
        _insert_report(connection, report_id=100, user_id=None, account_id=None)
        _insert_report(connection, report_id=200, user_id=7, account_id=9001)
        _insert_report(connection, report_id=300, user_id=7, account_id=501)
        _insert_report(connection, report_id=400, user_id=7, account_id=501)
        _insert_report(connection, report_id=500, user_id=7, account_id=7777)
        _insert_report(connection, report_id=600, user_id=7, account_id=501)
        _insert_document(connection, document_id=31, legacy_report_id=999, user_id=7)
        _insert_document(connection, document_id=32, legacy_report_id=100, user_id=7)
        _insert_document(connection, document_id=33, legacy_report_id=400, user_id=8)
        _insert_document(connection, document_id=34, legacy_report_id=None, user_id=7)
        _insert_document(connection, document_id=35, legacy_report_id=300, user_id=7)
        connection.execute(
            sa.text(
                "UPDATE report_documents SET retracted_at = NULL, retracted_reason = NULL WHERE id = 35"
            )
        )
        connection.commit()
        yield connection
    engine.dispose()


def _table_rows(connection: Any, table: str) -> list[dict[str, Any]]:
    return [
        dict(row)
        for row in connection.execute(sa.text(f"SELECT * FROM {table} ORDER BY id")).mappings().all()
    ]


_SQLITE_NORMALIZE_INVALID_LINKS_SQL = """
UPDATE report_documents
SET legacy_report_id = NULL,
    updated_at = now()
WHERE legacy_report_id IS NOT NULL
  AND NOT EXISTS (
      SELECT 1
      FROM reports
      WHERE reports.id = report_documents.legacy_report_id
        AND reports.user_id IS NOT NULL
        AND reports.user_id = report_documents.user_id
  )
"""

_SQLITE_ASSERT_LINK_INTEGRITY_SQL = """
SELECT report_documents.id
FROM report_documents
LEFT JOIN reports
  ON reports.id = report_documents.legacy_report_id
 AND reports.user_id = report_documents.user_id
 AND reports.user_id IS NOT NULL
WHERE report_documents.legacy_report_id IS NOT NULL
  AND reports.id IS NULL
ORDER BY report_documents.id
LIMIT 1
"""

_SQLITE_BACKFILL_MISSING_DOCUMENTS_SQL = """
INSERT OR IGNORE INTO report_documents (
    legacy_report_id, user_id, account_id, report_type, title,
    content_markdown, object_path, status, generated_at, subject_ts_code,
    sections, citations, confidence, model, audit_id, external_audit_id,
    missing_sections, retracted_at, retracted_reason
)
SELECT
    reports.id,
    reports.user_id,
    COALESCE(
        (
            SELECT exact_account.id
            FROM investment_accounts AS exact_account
            WHERE exact_account.user_id = reports.user_id
              AND exact_account.id = reports.account_id
            LIMIT 1
        ),
        (
            SELECT legacy_account.id
            FROM investment_accounts AS legacy_account
            WHERE legacy_account.user_id = reports.user_id
              AND legacy_account.legacy_account_id = reports.account_id
            ORDER BY legacy_account.id
            LIMIT 1
        )
    ),
    reports.report_type,
    reports.title,
    reports.content_markdown,
    reports.file_path,
    reports.status,
    reports.generated_at,
    reports.subject_ts_code,
    reports.sections,
    reports.citations,
    reports.confidence,
    reports.model,
    reports.audit_id,
    reports.external_audit_id,
    reports.missing_sections,
    reports.retracted_at,
    reports.retracted_reason
FROM reports
JOIN app_users ON app_users.id = reports.user_id
WHERE reports.user_id IS NOT NULL
  AND NOT EXISTS (
      SELECT 1
      FROM report_documents
      WHERE report_documents.legacy_report_id = reports.id
        AND report_documents.user_id = reports.user_id
  )
"""

_SQLITE_ALIGN_LINKED_STATUS_SQL = """
UPDATE reports
SET status = (
        SELECT report_documents.status
        FROM report_documents
        WHERE report_documents.legacy_report_id = reports.id
          AND report_documents.user_id = reports.user_id
    ),
    retracted_at = (
        SELECT report_documents.retracted_at
        FROM report_documents
        WHERE report_documents.legacy_report_id = reports.id
          AND report_documents.user_id = reports.user_id
    ),
    retracted_reason = (
        SELECT report_documents.retracted_reason
        FROM report_documents
        WHERE report_documents.legacy_report_id = reports.id
          AND report_documents.user_id = reports.user_id
    ),
    updated_at = now()
WHERE reports.user_id IS NOT NULL
  AND EXISTS (
      SELECT 1
      FROM report_documents
      WHERE report_documents.legacy_report_id = reports.id
        AND report_documents.user_id = reports.user_id
        AND (
            reports.status IS NOT report_documents.status
            OR reports.retracted_at IS NOT report_documents.retracted_at
            OR reports.retracted_reason IS NOT report_documents.retracted_reason
        )
  )
"""


def _run_sqlite_equivalent_migration(
    connection: Any,
    *,
    fail_before_step: int | None = None,
) -> None:
    """Exercise migration 107 semantics without executing PostgreSQL-only SQL."""

    steps = (
        _SQLITE_NORMALIZE_INVALID_LINKS_SQL,
        _SQLITE_ASSERT_LINK_INTEGRITY_SQL,
        _SQLITE_BACKFILL_MISSING_DOCUMENTS_SQL,
        _SQLITE_ALIGN_LINKED_STATUS_SQL,
    )
    for step, sql in enumerate(steps):
        if fail_before_step == step:
            raise RuntimeError("simulated backfill failure")
        result = connection.execute(sa.text(sql))
        if step == 1 and result.first() is not None:
            raise RuntimeError("SQLite equivalent link integrity assertion failed")


def test_migration_107_normalizes_invalid_links_backfills_and_is_idempotent(
) -> None:
    with _migration_database() as connection:
        documents_before = {row["id"]: row for row in _table_rows(connection, "report_documents")}
        reports_before = {row["id"]: row for row in _table_rows(connection, "reports")}
        connection.commit()

        with connection.begin():
            _run_sqlite_equivalent_migration(connection)

        documents_after = {row["id"]: row for row in _table_rows(connection, "report_documents")}
        reports_after = {row["id"]: row for row in _table_rows(connection, "reports")}
        for document_id in (31, 32, 33):
            before = documents_before[document_id]
            after = documents_after[document_id]
            assert after["legacy_report_id"] is None
            assert after["updated_at"] == "normalized-now"
            assert {
                key: value for key, value in after.items() if key not in {"legacy_report_id", "updated_at"}
            } == {
                key: value for key, value in before.items() if key not in {"legacy_report_id", "updated_at"}
            }

        assert documents_after[34] == documents_before[34]  # native pure document
        assert documents_after[35] == documents_before[35]  # valid same-owner link, including updated_at
        assert reports_after[300] == reports_before[300]  # aligned ledger does not refresh updated_at
        by_link = {
            row["legacy_report_id"]: row
            for row in documents_after.values()
            if row["legacy_report_id"] is not None
        }
        assert 100 not in by_link  # system report is never projected
        assert by_link[200]["user_id"] == 7 and by_link[200]["account_id"] == 501
        assert by_link[600]["account_id"] == 501
        assert by_link[400]["user_id"] == 7 and by_link[400]["id"] != 33
        assert by_link[500]["account_id"] is None
        assert documents_after[33]["user_id"] == 8 and documents_after[33]["legacy_report_id"] is None
        invalid_count = connection.execute(
            sa.text(
                """
                SELECT COUNT(*)
                FROM report_documents AS d
                LEFT JOIN reports AS r
                  ON r.id = d.legacy_report_id
                 AND r.user_id = d.user_id
                 AND r.user_id IS NOT NULL
                WHERE d.legacy_report_id IS NOT NULL AND r.id IS NULL
                """
            )
        ).scalar_one()
        assert invalid_count == 0

        first_run = (_table_rows(connection, "reports"), _table_rows(connection, "report_documents"))
        connection.commit()
        with connection.begin():
            _run_sqlite_equivalent_migration(connection)
        second_run = (_table_rows(connection, "reports"), _table_rows(connection, "report_documents"))
        assert second_run == first_run


def test_sqlite_backfill_account_mapping_is_deterministic_and_cross_version_safe() -> None:
    with _migration_database() as connection:
        with connection.begin():
            _run_sqlite_equivalent_migration(connection)

        rows = {
            row["legacy_report_id"]: row
            for row in _table_rows(connection, "report_documents")
            if row["legacy_report_id"] is not None
        }

        assert rows[600]["account_id"] == 501  # exact id wins over same-user legacy id 503
        assert rows[200]["account_id"] == 501  # smallest same-user legacy id wins over 504
        assert rows[500]["account_id"] is None  # cross-user legacy id 505 must not match

    order_by_clauses = re.findall(
        r"ORDER\s+BY\s+(.*?)\s+LIMIT\s+1",
        _SQLITE_BACKFILL_MISSING_DOCUMENTS_SQL,
        flags=re.IGNORECASE | re.DOTALL,
    )
    assert order_by_clauses == ["legacy_account.id"]
    assert all("reports." not in clause for clause in order_by_clauses)


def test_migration_107_upgrade_failure_rolls_back_normalization(
) -> None:
    with _migration_database() as connection:
        original = _table_rows(connection, "report_documents")
        connection.commit()
        with pytest.raises(RuntimeError, match="simulated backfill failure"):
            with connection.begin():
                _run_sqlite_equivalent_migration(
                    connection,
                    fail_before_step=2,
                )

        assert _table_rows(connection, "report_documents") == original


def test_migration_107_integrity_assertion_fails_loudly(monkeypatch: pytest.MonkeyPatch) -> None:
    migration = _load_migration()
    assertion = _AssertionBind((77,))
    monkeypatch.setattr(migration.op, "get_bind", lambda: assertion)

    with pytest.raises(RuntimeError, match="document_id=77"):
        migration._assert_link_integrity()


def test_migration_107_source_guards_detach_only_pointer_and_timestamp() -> None:
    migration = _load_migration()
    source = (_ROOT / "alembic/versions/20260719_107_report_dual_table_reconcile.py").read_text(
        encoding="utf-8"
    )
    normalize_set = migration._NORMALIZE_INVALID_LINKS_SQL.split("SET", 1)[1].split("WHERE", 1)[0]

    assert "legacy_report_id = NULL" in normalize_set
    assert "updated_at = now()" in normalize_set
    assert "user_id" not in normalize_set and "account_id" not in normalize_set
    assert "title" not in normalize_set and "generated_at" not in normalize_set
    assert "DELETE" not in source.upper()
    assert re.search(r"\b(?:69|70)\b", source) is None
    assert "WHERE r.id = d.legacy_report_id" in migration._NORMALIZE_INVALID_LINKS_SQL


def test_migration_107_lossy_irreversible_downgrade_guard(monkeypatch: pytest.MonkeyPatch) -> None:
    migration = _load_migration()
    monkeypatch.delenv("ALLOW_LOSSY_DOWNGRADE_107", raising=False)

    with pytest.raises(RuntimeError, match="ALLOW_LOSSY_DOWNGRADE_107=1"):
        migration.downgrade()

    monkeypatch.setenv("ALLOW_LOSSY_DOWNGRADE_107", "1")
    migration.downgrade()
    source = (_ROOT / "alembic/versions/20260719_107_report_dual_table_reconcile.py").read_text(
        encoding="utf-8"
    )
    assert "LOSSY/IRREVERSIBLE" in source
    assert "Deliberate no-op" in source
    assert "op.drop" not in source and "DELETE FROM report_documents" not in source


def test_alembic_has_one_current_head() -> None:
    script = ScriptDirectory.from_config(Config(str(_ROOT / "alembic.ini")))
    assert script.get_heads() == ["20260902_116"]
