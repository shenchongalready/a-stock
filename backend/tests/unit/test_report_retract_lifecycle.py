"""RETRACTED 报告生命周期(B1 传播报告处置前置·2026-07-10)。
钉子1(surfacing 硬门):列表/详情正文/周报/业务键复用 + 顺手两面(新闻退役引用 guard/
决策计划源读)全排 RETRACTED;详情=tombstone 荐案(元数据+状态·正文域置空)。"""
from __future__ import annotations

from contextlib import contextmanager
from pathlib import Path
from typing import Any

import pytest

pytestmark = pytest.mark.unit

_REPO_ROOT = Path(__file__).resolve().parents[2]


class _StatusResult:
    def __init__(self, row: dict[str, Any] | None):
        self.row = row

    def mappings(self):
        return self

    def one_or_none(self):
        return self.row

    def scalar_one_or_none(self):
        return None if self.row is None else self.row.get("id")


class _StatusSession:
    def __init__(self, row: dict[str, Any] | None):
        self.row = row
        self.calls: list[tuple[str, dict[str, Any]]] = []

    def execute(self, statement, params):
        sql = str(statement)
        self.calls.append((sql, dict(params)))
        if "UPDATE report_documents" in sql:
            return _StatusResult(self.row)
        if "UPDATE reports" in sql:
            return _StatusResult({"id": self.row.get("legacy_report_id") if self.row else None})
        raise AssertionError(f"unexpected SQL: {sql}")


def _install_status_session(monkeypatch, row: dict[str, Any] | None) -> _StatusSession:
    import src.services.account.account_report_service as ars

    session = _StatusSession(row)

    @contextmanager
    def fake_session_scope():
        yield session

    monkeypatch.setattr(ars, "session_scope", fake_session_scope)
    return session


def test_mark_status_uses_dedicated_boolean_retraction_bind(monkeypatch):
    import src.services.account.account_report_service as ars
    from src.services.report.report_service import REPORT_STATUSES

    assert "RETRACTED" in REPORT_STATUSES
    session = _install_status_session(monkeypatch, None)
    ars.mark_user_report_status(1, 9, "RETRACTED")  # 写路径可设(退役动作走此或 Codex 直 UPDATE)
    sql, params = session.calls[0]
    assert sql.count(":status") == 1
    assert "SET status = :status" in sql
    assert "CASE WHEN :is_retracted THEN now() ELSE retracted_at END" in sql
    assert params["status"] == "RETRACTED"
    assert params["is_retracted"] is True
    with pytest.raises(ValueError):
        ars.mark_user_report_status(1, 9, "MADE_UP")


# ─────────────── 列表:默认排·显式查询放行 ───────────────

def _capture_list(monkeypatch, **kwargs):
    import src.services.account.account_report_service as ars

    captured: dict[str, Any] = {}

    def fake_fetch_all(sql, params=None):
        captured["sql"], captured["params"] = sql, params or {}
        return []

    monkeypatch.setattr(ars, "fetch_all", fake_fetch_all)
    ars.list_user_reports(1, **kwargs)
    return captured


def test_list_default_excludes_retracted(monkeypatch):
    captured = _capture_list(monkeypatch)
    assert "status <> 'RETRACTED'" in captured["sql"]  # 钉子1:默认列表排


def test_list_explicit_status_query_is_informed(monkeypatch):
    captured = _capture_list(monkeypatch, status="RETRACTED")
    assert "status = :status" in captured["sql"] and "status <> 'RETRACTED'" not in captured["sql"]
    assert captured["params"]["status"] == "RETRACTED"  # 显式查询=知情·放行(治理场景可列)


# ─────────────── 详情:tombstone(正文域置空) ───────────────

_ROW = {"id": 9, "legacy_report_id": None, "user_id": 1, "account_id": 3, "report_type": "stock",
        "title": "T", "content_markdown": "被污染正文", "file_path": "x.md", "status": "RETRACTED",
        "generated_at": "2026-07-01", "created_at": "c", "updated_at": "u", "subject_ts_code": "000001.SZ",
        "sections": [{"key": "conclusion", "content": "污染"}], "citations": [{"u": 1}],
        "confidence": 0.8, "model": "m", "audit_id": "a1", "external_audit_id": None, "missing_sections": [],
        "retracted_at": "2026-07-10T09:00:00", "retracted_reason": "B1 传播报告退役"}


def test_mark_archived_preserves_retracted_at(monkeypatch):
    import src.services.account.account_report_service as ars

    session = _install_status_session(
        monkeypatch,
        {**_ROW, "status": "ARCHIVED", "retracted_at": "existing-retracted-at"},
    )
    out = ars.mark_user_report_status(1, 9, "ARCHIVED")

    sql, params = session.calls[0]
    assert params == {
        "status": "ARCHIVED",
        "is_retracted": False,
        "report_id": 9,
        "user_id": 1,
    }
    assert "ELSE retracted_at END" in sql
    assert out is not None and out["status"] == "ARCHIVED"
    assert out["retracted_at"] == "existing-retracted-at"


def test_mark_retracted_sets_timestamp_and_returns_tombstone(monkeypatch):
    import src.services.account.account_report_service as ars

    session = _install_status_session(monkeypatch, {**_ROW, "retracted_at": "new-retracted-at"})
    out = ars.mark_user_report_status(1, 9, "RETRACTED")

    assert session.calls[0][1]["is_retracted"] is True
    assert out is not None and out["status"] == "RETRACTED"
    assert out["retracted_at"] == "new-retracted-at"
    assert out["content_markdown"] is None and out["file_path"] is None
    assert out["sections"] == [] and out["citations"] == []


def test_mark_status_non_owner_still_returns_none(monkeypatch):
    import src.services.account.account_report_service as ars

    session = _install_status_session(monkeypatch, None)
    assert ars.mark_user_report_status(22, 9, "ARCHIVED") is None
    sql, params = session.calls[0]
    assert "WHERE id = :report_id AND user_id = :user_id" in sql
    assert params["report_id"] == 9
    assert params["user_id"] == 22


def test_detail_retracted_returns_tombstone_without_body(monkeypatch):
    import src.services.account.account_report_service as ars

    monkeypatch.setattr(ars, "fetch_one", lambda sql, params: dict(_ROW))
    out = ars.get_user_report(1, 9)
    assert out["status"] == "RETRACTED" and out["title"] == "T"  # 元数据在(退役≠不存在)
    assert out["content_markdown"] is None and out["file_path"] is None  # 正文不泄露
    assert out["sections"] == [] and out["citations"] == [] and out["confidence"] is None
    # ③ 留痕点亮(迁移 093·裁案 1):tombstone 带退役时间/原因
    assert out["retracted_at"] == "2026-07-10T09:00:00" and out["retracted_reason"] == "B1 传播报告退役"


def test_detail_active_report_unchanged(monkeypatch):
    import src.services.account.account_report_service as ars

    monkeypatch.setattr(ars, "fetch_one", lambda sql, params: {**_ROW, "status": "READY"})
    out = ars.get_user_report(1, 9)
    assert out["content_markdown"] == "被污染正文" and out["status"] == "READY"  # 非退役全量路径不变


# ─────────────── 其余读面 + 业务键(source 断言) ───────────────

def test_all_surfacing_paths_exclude_retracted():
    checks = {
        "src/services/report/report_service.py": "NOT IN ('FAILED', 'RETRACTED')",   # 业务键复用集
        "src/schedulers/jobs.py": "AND status <> 'RETRACTED'",                        # 周报聚合
        "src/services/news/store.py": "AND status <> 'RETRACTED'",                    # 新闻退役引用 guard
        "src/services/ops/decision_journal_service.py": "AND status <> 'RETRACTED'",  # 决策计划源读
    }
    for rel, needle in checks.items():
        t = (_REPO_ROOT / rel).read_text(encoding="utf-8")
        assert needle in t, f"{rel} 缺 RETRACTED 排除:{needle}"
