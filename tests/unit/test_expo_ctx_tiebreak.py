"""EXPO-CTX 确定性 tie-break 守卫 · industry_membership LATERAL 两处 ORDER BY 含确定 tie-break。

两路 LATERAL(load_exposure_panel_context inline <1000 路 + load_exposure_panel_context_between ≥1000 路
及 5 个 _between 消费方共用)的 `ORDER BY im.in_date DESC LIMIT 1` 在多源重叠时有 tie(unique 含 source →
同股同 in_date 多 industry/source 可并存)→ 两路独立查可分歧选行。加 `, im.industry_code, im.source`
令两路确定性选同一行(bug-closer)。

**byte-safe 依据**:Codex Gate②(2026-06-30)实证 industry_membership level=1 同 (ts_code,in_date) **零 tie**
→ tie-break 在当前数据 = no-op、Gate① sha256 不变;只在未来多源重叠时生效、令两路一致。

SQL 层改、mock 旁路 DB → 此 unit 只 capture 生成的 SQL 串、断含 tie-break 列(industry_code + source)。
"""
from __future__ import annotations

from datetime import date

import pytest

from src.repositories import risk_model_repository as rmr
from src.repositories.risk_model_repository_parts import factor_exposures  # B1 拆分:load_exposure_panel_context/_between 落此 part,fetch_all mock 靶随之

pytestmark = pytest.mark.unit

AS_OF = date(2026, 6, 26)
_TIEBREAK = "ORDER BY im.in_date DESC, im.industry_code, im.source"


def _capture_sql(monkeypatch) -> dict:
    cap: dict = {}
    monkeypatch.setattr(factor_exposures, "fetch_all", lambda sql, params: cap.update(sql=str(sql)) or [])
    return cap


def test_inline_lateral_has_deterministic_tiebreak(monkeypatch):
    # <1000 路:inline LATERAL
    cap = _capture_sql(monkeypatch)
    rmr.load_exposure_panel_context(AS_OF, ts_codes=["000001.SZ"])
    assert _TIEBREAK in cap["sql"]


def test_between_lateral_has_deterministic_tiebreak(monkeypatch):
    # ≥1000 路 + 5 个 _between 消费方共用的 LATERAL
    cap = _capture_sql(monkeypatch)
    rmr.load_exposure_panel_context_between(start_date=AS_OF, end_date=AS_OF)
    assert _TIEBREAK in cap["sql"]
