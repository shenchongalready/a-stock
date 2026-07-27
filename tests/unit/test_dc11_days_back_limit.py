"""DC-11 修复(2026-07-10):build_postmarket_enrichment_decision 的 days_back_limit 接参真限窗。
原形参声明后全函数体零使用(jobs.py 配 10 被静默吞)→ enrichment 缺口大时回补窗口无上限。"""
from __future__ import annotations

from datetime import date, datetime

import pytest

pytestmark = pytest.mark.unit


def _wire(monkeypatch, *, enrichment_lag_days: int):
    import src.services.data_sync.data_incremental_schedule_service as svc

    target = date(2026, 7, 9)

    def fake_latest(datasets):
        keys = list(datasets)
        if "daily" in keys:  # core_latest 探测
            return {"daily": target, "daily_basic": target}
        # enrichment 落后 enrichment_lag_days 天
        from datetime import timedelta

        return {key: target - timedelta(days=enrichment_lag_days) for key in keys}

    monkeypatch.setattr(svc, "latest_dataset_dates", fake_latest)
    monkeypatch.setattr(svc, "_open_trade_dates", lambda start, end: [start, end])
    # ADJ-T0 ② 后 target 改自日历(lag_days=0·非 min(core_latest))——桩同日语义等价
    monkeypatch.setattr(svc, "_latest_closed_trade_date", lambda today, *, exchange="SSE", lag_days=1: target)
    return svc, target


def test_gap_over_limit_capped_to_floor(monkeypatch):
    svc, target = _wire(monkeypatch, enrichment_lag_days=40)
    out = svc.build_postmarket_enrichment_decision(
        now=datetime(2026, 7, 9, 21, 0), days_back_limit=10
    )
    assert out["should_queue"] is True and out["window_capped"] is True
    # 起点被限到 target - 10(不早于 limit 下界);_days_back_for_range = (end-start).days + 2
    assert out["payload"]["days_back"] == 12  # 10 + 2(既有 buffer 语义不变)
    assert out["payload"]["days_back"] < 40  # 无界病灶死法:缺口 40 天不再全量回补


def test_gap_within_limit_unchanged(monkeypatch):
    svc, target = _wire(monkeypatch, enrichment_lag_days=3)
    out = svc.build_postmarket_enrichment_decision(
        now=datetime(2026, 7, 9, 21, 0), days_back_limit=10
    )
    assert out["should_queue"] is True and out["window_capped"] is False
    # 缺口 3 天:start = latest+1 → 窗 2 天 → +2 buffer = 4(原行为原样·limit 不缩小正常窗)
    assert out["payload"]["days_back"] == 4
