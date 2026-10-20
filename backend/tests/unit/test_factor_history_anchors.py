"""task#18 乙修 · factor_history backfill SQL 锚点对齐 factor_anchors(消手抄魔数)。

valuation/liquidity/momentum band 的锚点从 factor_anchors 注入 SQL 参数 → 改 anchor 后 SQL 自动跟、不再手抄。
真库重刷(valuation 口径从旧 8/80 对齐到生产 14.43/229.39)是 Codex 门;此处证 SQL 用的锚点 == factor_anchors。
"""
from __future__ import annotations

from datetime import date

import pytest

from src.config import factor_anchors as anchors
from src.services.factor import factor_history_service as fhs

pytestmark = pytest.mark.unit


def _capture(monkeypatch) -> dict:
    cap: dict = {}
    monkeypatch.setattr(fhs, "fetch_val", lambda sql, params: cap.update(sql=str(sql), params=params) or 0)
    fhs._backfill_factor_history_window(
        start_date=date(2026, 1, 1), end_date=date(2026, 6, 26), ts_codes=["000001.SZ"], ingest_batch_id="b",
    )
    return cap


def test_sql_params_equal_factor_anchors(monkeypatch):
    p = _capture(monkeypatch)["params"]
    # valuation:改 anchor → SQL 自动跟
    assert p["pe_best"] == anchors.VALUATION_PE_TTM.best and p["pe_worst"] == anchors.VALUATION_PE_TTM.worst
    assert p["pb_best"] == anchors.VALUATION_PB.best and p["pb_worst"] == anchors.VALUATION_PB.worst
    assert p["ps_best"] == anchors.VALUATION_PS_TTM.best and p["ps_worst"] == anchors.VALUATION_PS_TTM.worst
    # liquidity / momentum band(value-preserving 但去手抄)
    assert (p["liq_low"], p["liq_high"], p["liq_ideal_low"], p["liq_ideal_high"]) == (
        anchors.LIQUIDITY_TURNOVER_RATE.low, anchors.LIQUIDITY_TURNOVER_RATE.high,
        anchors.LIQUIDITY_TURNOVER_RATE.ideal_low, anchors.LIQUIDITY_TURNOVER_RATE.ideal_high,
    )
    assert (p["mom20_low"], p["mom20_high"], p["mom20_ideal_low"], p["mom20_ideal_high"]) == (
        anchors.MOMENTUM_RET_20D.low, anchors.MOMENTUM_RET_20D.high,
        anchors.MOMENTUM_RET_20D.ideal_low, anchors.MOMENTUM_RET_20D.ideal_high,
    )
    assert (p["mom60_low"], p["mom60_high"], p["mom60_ideal_low"], p["mom60_ideal_high"]) == (
        anchors.MOMENTUM_RET_60D.low, anchors.MOMENTUM_RET_60D.high,
        anchors.MOMENTUM_RET_60D.ideal_low, anchors.MOMENTUM_RET_60D.ideal_high,
    )


def test_sql_de_magicked_and_formula_aligned(monkeypatch):
    sql = _capture(monkeypatch)["sql"]
    # 手抄魔数已消(不再字面 (80 - pe_ttm) / (80 - 8) 等)
    assert "(80 - pe_ttm)" not in sql and "(8 - pb)" not in sql and "(10 - ps_ttm)" not in sql
    # 公式对齐 _score_lower_better = clamp((worst-x)/(worst-best)*100)
    assert "(:pe_worst - pe_ttm) / (:pe_worst - :pe_best) * 100" in sql
    assert "(:pb_worst - pb) / (:pb_worst - :pb_best) * 100" in sql
    # band 也用参数(防漂移)
    assert "BETWEEN :mom20_ideal_low AND :mom20_ideal_high" in sql
    assert "BETWEEN :liq_ideal_low AND :liq_ideal_high" in sql


def test_valuation_anchors_are_production_not_old_handcopied():
    # 乙修核心:valuation 口径对齐生产锚点(14.43/229.39…),不再是旧手抄的 8/80、0.8/8、0.5/10
    assert anchors.VALUATION_PE_TTM.best != 8.0 and anchors.VALUATION_PE_TTM.worst != 80.0
    assert anchors.VALUATION_PE_TTM.best == pytest.approx(14.43157) and anchors.VALUATION_PE_TTM.worst == pytest.approx(229.39115)


def test_composite_kept_4dim_pit_by_design(monkeypatch):
    # composite 保留 PIT 4 维(0.30/0.15/0.35/0.20)、不收敛到生产 9 维
    sql = _capture(monkeypatch)["sql"]
    assert "PIT 4 维" in sql and "valuation_score * 0.30" in sql and "momentum_score * 0.35" in sql
