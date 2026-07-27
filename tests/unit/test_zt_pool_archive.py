"""涨停池盘后归档(裁定包 2026-07-09·迁移 092)。

覆盖:三池全归档 + upsert 幂等键 / degraded 池诚实跳过(不写假空日)/ 无 ts_code 行不落 /
job 注册(17:00 工作日 skip_holidays·内联)/ 迁移 092 形状。
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

import src.services.providers.eastmoney_zt_pool_service as zt

pytestmark = pytest.mark.unit

_REPO_ROOT = Path(__file__).resolve().parents[2]


def _item(ts_code="300001.SZ", **extra):
    return {"ts_code": ts_code, "name": "n", "price": 10.0, "limit_up_price": 10.0, "pct": 20.0,
            "limit_days": 2, "first_seal": "09:31:00", "last_seal": "09:31:00", "seal_fund": 1e8,
            "break_times": 0, "turnover": 5.0, "industry": "半导体", "zt_stat": "2天2板",
            "float_mv": 1e9, "source": "eastmoney_push2ex", **extra}


def _wire(monkeypatch, replies):
    writes: list = []
    monkeypatch.setattr(zt, "fetch_zt_pool", lambda day, tier="zt": replies[tier])
    import src.infrastructure.postgres as pg

    monkeypatch.setattr(pg, "execute", lambda sql, params: writes.append((sql, params)) or 1)
    return writes


def test_archive_all_tiers_upsert(monkeypatch):
    replies = {
        "zt": {"items": [_item("300001.SZ"), _item("300002.SZ")], "tc": 2, "degraded": False},
        "zb": {"items": [_item("300003.SZ")], "tc": 1, "degraded": False},
        "yesterday": {"items": [], "tc": 0, "degraded": False},  # 该日无记录=合法空
    }
    writes = _wire(monkeypatch, replies)
    out = zt.archive_zt_pool("20260709")
    assert out["trade_date"] == "2026-07-09"
    assert out["tiers"] == {"zt": 2, "zb": 1, "yesterday": 0} and out["degraded_tiers"] == []
    sql, params = writes[0]
    assert "INSERT INTO ts_zt_pool" in sql
    assert "ON CONFLICT (trade_date, tier, ts_code) DO UPDATE" in sql  # 幂等:重跑覆盖当日
    assert params["trade_date"] == "2026-07-09" and params["tier"] == "zt"


def test_degraded_tier_skipped_not_fake_empty(monkeypatch):
    # 源异(tc>0 但 pool 空)→ 该池不落行(假空日比缺日更毒)·留痕于 degraded_tiers
    replies = {
        "zt": {"items": [], "tc": 42, "degraded": True},
        "zb": {"items": [_item()], "tc": 1, "degraded": False},
        "yesterday": {"items": [], "tc": 0, "degraded": False},
    }
    writes = _wire(monkeypatch, replies)
    out = zt.archive_zt_pool("20260709")
    assert out["degraded_tiers"] == ["zt"] and "zt" not in out["tiers"]
    assert all(p["tier"] != "zt" for _, p in writes)


def test_missing_ts_code_row_not_written(monkeypatch):
    replies = {
        "zt": {"items": [_item(""), _item("300001.SZ")], "tc": 2, "degraded": False},
        "zb": {"items": [], "tc": 0, "degraded": False},
        "yesterday": {"items": [], "tc": 0, "degraded": False},
    }
    writes = _wire(monkeypatch, replies)
    out = zt.archive_zt_pool("20260709")
    assert out["tiers"]["zt"] == 1 and len(writes) == 1


def test_job_registered_postmarket_weekdays():
    src = (_REPO_ROOT / "src/schedulers/jobs.py").read_text(encoding="utf-8")
    anchor = src.index('name="zt_pool_archive"')
    block = src[anchor : anchor + 500]
    assert "cron_hour=17" in block and "cron_weekdays=(0, 1, 2, 3, 4)" in block
    assert "skip_holidays=True" in block
    assert "job_zt_pool_archive" in block


def test_migration_092_shape():
    src = (_REPO_ROOT / "alembic/versions/20260709_092_ts_zt_pool_archive.py").read_text(encoding="utf-8")
    assert 'revision = "20260709_092"' in src and 'down_revision = "20260708_091"' in src
    assert "CREATE TABLE IF NOT EXISTS ts_zt_pool" in src
    assert "UNIQUE (trade_date, tier, ts_code)" in src
