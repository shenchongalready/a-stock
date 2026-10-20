"""P-10 修复车:event_stock_impacts dedup + uq(event_id, ts_code)(2026-07-10·which-wins 已裁)。
存量 111 组/225 行同轮重插(payload 无差异·仅 validated_at 异)——迁移 095 按最新验证审计保首行
+ 加 uq;写口 ON CONFLICT DO NOTHING 防再生(冲突不重复扇出)。"""
from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

pytestmark = pytest.mark.unit

_REPO_ROOT = Path(__file__).resolve().parents[2]
_MIGRATION_095 = _REPO_ROOT / "alembic/versions/20260710_095_event_impacts_dedup_uq.py"


# ─────────────── 迁移 095:which-wins dedup + uq ───────────────


def test_migration_095_dedup_key_and_uq():
    text = _MIGRATION_095.read_text(encoding="utf-8")
    upgrade_body = text.split("def upgrade")[1].split("def downgrade")[0]
    downgrade_body = text.split("def downgrade")[1]
    assert "PARTITION BY event_id, ts_code" in upgrade_body
    # which-wins 裁定键逐字:最新验证审计胜(ISO 文本字典序=时间序)·NULLS LAST·id 兜底
    assert "(market_validation->>'validated_at') DESC NULLS LAST" in upgrade_body
    assert "updated_at DESC" in upgrade_body and "id DESC" in upgrade_body
    assert "ranked.rn > 1" in upgrade_body  # 每组只删非首行
    assert "ADD CONSTRAINT uq_event_stock_impacts_event_ts UNIQUE (event_id, ts_code)" in upgrade_body
    assert "DROP CONSTRAINT IF EXISTS uq_event_stock_impacts_event_ts" in downgrade_body
    assert "ADD CONSTRAINT" not in downgrade_body  # downgrade 只撤约束(删行不可逆·docstring 已记)
    assert 'down_revision = "20260710_094"' in text  # 链上 094


# ─────────────── 写口:ON CONFLICT DO NOTHING·冲突不重复扇出 ───────────────


def _run_insert(monkeypatch, *, returning):
    import src.services.action_queue_producers as producers
    import src.services.event_query.impacts as impacts

    captured: dict[str, Any] = {}

    def fake_returning(sql, params):
        captured["sql"], captured["params"] = sql, params
        return returning

    fanout: list[dict[str, Any]] = []
    monkeypatch.setattr(impacts, "fetch_one_returning", fake_returning)
    monkeypatch.setattr(producers, "produce_event_hits", lambda **kw: fanout.append(kw) or {"created": 1})
    impacts.insert_event_impact(
        {
            "event_id": "EV1", "ts_code": "600519.SH", "stock_name": "贵州茅台",
            "impact_direction": "positive", "impact_level": "direct", "impact_path": "p",
            "mapping_confidence": 0.9, "final_confidence": 0.9,
            "market_validation": {}, "reasoning": "r", "risks": "k", "metadata": {},
        }
    )
    return captured, fanout


def test_write_port_has_conflict_guard_and_fans_out_on_insert(monkeypatch):
    captured, fanout = _run_insert(monkeypatch, returning={"id": 5})
    assert "ON CONFLICT DO NOTHING" in captured["sql"]  # 迁移 095 uq 后 = 同轮重插 DB 兜底
    assert "RETURNING id" in captured["sql"]
    assert len(fanout) == 1 and fanout[0]["event_impact_id"] == 5  # 真插入才扇出


def test_write_port_conflict_skips_fanout(monkeypatch):
    # 冲突(重插)→ RETURNING 空 → 不再产第二行、也不重复 EVENT_HIT 告警(首行已扇出)
    _, fanout = _run_insert(monkeypatch, returning=None)
    assert fanout == []
