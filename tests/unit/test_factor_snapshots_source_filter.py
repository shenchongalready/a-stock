"""task#11 主键加 source · 读者 source 过滤 + UPSERT ON CONFLICT 加 source。

PK (ts_code,factor_date,factor_name,source) 后 A/B/zoo 同名因子并存;读者须按 source 过滤(否则读到错
口径的行)、UPSERT 须按四列冲突(否则跨 source 仍覆盖)。SQL 串断言(真库行为 = Codex 门)。
"""
from __future__ import annotations

from contextlib import contextmanager
from datetime import date

import pytest

from src.services.account import account_rebalance_service as ars
from src.services.data_sync import data_catchup_plan_service as dcps
from src.repositories import timescale_analytics_store as tas

pytestmark = pytest.mark.unit


def test_composite_alpha_filters_source_factor_service(monkeypatch):
    captured: dict = {}
    monkeypatch.setattr(ars, "fetch_all", lambda sql, params: captured.update(sql=sql, params=params) or [])
    ars._composite_alpha(["000001.SZ"], date(2026, 6, 26))
    assert "source = 'factor_service'" in captured["sql"]
    assert "factor_name = 'composite_score'" in captured["sql"]  # 仍只取 composite


def test_catchup_factor_readiness_is_exact_and_filters_source(monkeypatch):
    captured: dict = {}
    monkeypatch.setattr(dcps, "_one", lambda sql, params: captured.update(sql=sql, params=params) or {
        "factor_snapshot_ready": True,
        "regime_ready": True,
        "coverage_snapshot_ready": True,
        "coverage_summary_ready": True,
        "daily_returns_ready": True,
        "market_returns_ready": True,
        "factor_validation_ready": True,
        "event_pending_count": 0,
        "event_source_latest": None,
        "event_snapshot_latest": None,
    })
    dcps._factor_snapshot_catchup_action(sequence=1, target=date(2026, 6, 26), max_symbols=10)
    assert "factor_date = :research_target" in captured["sql"]
    assert "source = 'factor_service'" in captured["sql"]
    assert "MAX(factor_date)" not in captured["sql"]


# --- session_scope-based(list / upsert):FakeSession 捕获 SQL ------------------------- #
class _FakeResult:
    def mappings(self):
        return self

    def all(self):
        return []


class _FakeSession:
    def __init__(self):
        self.sqls: list[str] = []
        self.params: list = []

    def execute(self, sql, params=None):
        self.sqls.append(str(sql))
        self.params.append(params)
        return _FakeResult()


def _scope(session):
    @contextmanager
    def _cm():
        yield session

    return _cm


def test_list_factor_snapshots_defaults_to_factor_service(monkeypatch):
    sess = _FakeSession()
    monkeypatch.setattr(tas, "session_scope", _scope(sess))
    tas.TimescaleAnalyticsStore().list_factor_snapshots(ts_code="000001.SZ")
    assert "source = :source" in sess.sqls[-1]
    assert sess.params[-1]["source"] == "factor_service"  # 默认 A


def test_list_factor_snapshots_source_none_no_filter(monkeypatch):
    sess = _FakeSession()
    monkeypatch.setattr(tas, "session_scope", _scope(sess))
    tas.TimescaleAnalyticsStore().list_factor_snapshots(ts_code="000001.SZ", source=None)
    assert "source = :source" not in sess.sqls[-1]  # 显式 None → 全 source


def test_upsert_on_conflict_includes_source(monkeypatch):
    sess = _FakeSession()
    monkeypatch.setattr(tas, "session_scope", _scope(sess))
    tas.TimescaleAnalyticsStore().upsert_factor_snapshots(
        [{"ts_code": "000001.SZ", "factor_date": date(2026, 6, 26), "factor_name": "momentum_20d", "factor_value": 50.0, "source": "factor_history_asof"}]
    )
    joined = "\n".join(sess.sqls)
    assert "ON CONFLICT (ts_code, factor_date, factor_name, source)" in joined  # 四列冲突 → 跨 source 不覆盖


def test_factor_history_writer_on_conflict_includes_source():
    # B writer(factor_history_service)的 INSERT...ON CONFLICT 须四列冲突(否则 B 仍按三列覆盖 A 的同名因子)
    from pathlib import Path

    source = Path("src/services/factor/factor_history_service.py").read_text(encoding="utf-8")
    assert "ON CONFLICT (ts_code, factor_date, factor_name, source) DO UPDATE" in source
    assert "ON CONFLICT (ts_code, factor_date, factor_name)" + " DO UPDATE" not in source  # 旧三列冲突已无
    # source 是冲突键 → DO UPDATE SET 不再含 source = EXCLUDED.source(no-op);WHERE 不再含 source DISTINCT(死条件)
    assert "source = EXCLUDED.source" not in source
    assert "ts_factor_snapshots.source IS DISTINCT FROM EXCLUDED.source" not in source
