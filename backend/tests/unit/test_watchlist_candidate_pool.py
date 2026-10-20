"""B-1 候选池 · WatchlistRow 新字段默认值 + 迁移 082 契约(回填 CANDIDATE) + 归档释放 uq 行为。无真库。

真库 gate(Codex·合并后):apply 082 → 验存量行 stage='CANDIDATE' 全回填、ALTER 锁/耗时、uq 完好。
"""
from __future__ import annotations

from pathlib import Path

import pytest

import src.services.ops.watchlist_service as wl
from src.api.response_models import WatchlistRow

pytestmark = pytest.mark.unit

_MIGRATION = Path("alembic/versions/20260705_082_watchlist_candidate_pool.py")


def test_watchlist_row_serializes_new_fields_with_defaults():
    # 迁移前老 payload(无新字段)→ 默认值兜底、不炸
    row = WatchlistRow(
        id=1, family_id=None, user_id=7, account_id=None, ts_code="600519.SH",
        stock_name="贵州茅台", source="MANUAL", note=None, status="ACTIVE",
        created_at=None, updated_at=None,
    )
    assert row.stage == "CANDIDATE" and row.source_ref_id is None and row.stage_changed_at is None
    dumped = row.model_dump()
    assert dumped["stage"] == "CANDIDATE"  # 序列化含新字段默认值

    # 迁移后新 payload → 透传
    row2 = WatchlistRow(
        id=2, family_id=None, user_id=7, account_id=None, ts_code="920367.BJ",
        stock_name=None, source="SCREENER", note=None, status="ACTIVE",
        stage="VERIFYING", source_ref_id="snap:123", stage_changed_at="2026-07-05T10:00:00+08:00",
        created_at=None, updated_at=None,
    )
    assert row2.stage == "VERIFYING" and row2.source_ref_id == "snap:123"


def test_migration_082_contract():
    text = _MIGRATION.read_text(encoding="utf-8")
    assert 'revision = "20260705_082"' in text and 'down_revision = "20260701_081"' in text  # off head 081
    # 存量行回填口径:server_default 'CANDIDATE'(真库验 Codex)
    assert "ADD COLUMN IF NOT EXISTS stage VARCHAR(40) NOT NULL DEFAULT 'CANDIDATE'" in text
    assert "ADD COLUMN IF NOT EXISTS source_ref_id VARCHAR(120)" in text
    assert "ADD COLUMN IF NOT EXISTS stage_changed_at TIMESTAMPTZ NOT NULL DEFAULT now()" in text
    # downgrade 完整(三列全 DROP)
    for col in ("stage_changed_at", "source_ref_id", "stage"):
        assert f"DROP COLUMN IF EXISTS {col}" in text


def test_archive_sets_stage_and_releases_uq(monkeypatch):
    cap: list = []
    monkeypatch.setattr(wl, "execute", lambda sql, params: cap.append((sql, params)))
    out = wl.archive_watchlist_item("600519.sh", user_id=7, account_id=3)
    assert out == {"ts_code": "600519.SH", "archived": True}
    assert len(cap) == 1  # 单条 UPDATE 原子完成、禁两步分改
    sql, params = cap[0]
    assert "stage = 'ARCHIVED'" in sql and "status = 'ARCHIVED'" in sql  # 归档必须同时置 status 非 ACTIVE→释放偏唯一
    assert "stage_changed_at = now()" in sql and "updated_at = now()" in sql
    assert "user_id = :user_id" in sql and "account_id = :account_id" in sql  # scope 齐
    assert params == {"ts_code": "600519.SH", "user_id": 7, "account_id": 3}


def test_upsert_insert_leaves_stage_to_server_default(monkeypatch):
    # 新入池 INSERT 不显式写 stage → 靠 server_default 'CANDIDATE'(单一回填口径、防双写漂移)
    cap: list = []
    monkeypatch.setattr(wl, "execute", lambda sql, params: cap.append(sql))
    monkeypatch.setattr(wl, "fetch_one", lambda sql, params: None)
    monkeypatch.setattr(wl, "_stock_name", lambda code: None)
    wl.upsert_watchlist_item(ts_code="000001.SZ", user_id=7)
    insert_sql = next(s for s in cap if "INSERT INTO watchlist" in s)
    assert "stage" not in insert_sql
