"""EXPO-CTX-DIVERGENCE 差分台 · load_exposure_panel_context 两路 **Python/dict 层** 等价回归守卫。

load_exposure_panel_context(risk_model_repository.py)按 len(ts_codes) 分两路:
  - ≥1000:load_exposure_panel_context_between(as_of,as_of) 取全日行 + **Python 过滤**到 selected;
  - <1000:服务端 `b.ts_code = ANY(:ts_codes)` 预过滤。
两路用**同一 dict comprehension** 构造 {ts_code.upper(): {mcap, industry_code, industry_name}}。

**本差分台只覆盖 Python/dict 层等价**(给定相同 SQL 行集 → 两路 dict 逐键 byte-==:Python 过滤正确剔除
非 universe 行 + dict 构造逐字同 + NULL industry + dup-code 防御)。
**不覆盖 SQL 行集层**——以下真数据分歧风险经 mock 旁路 fetch_all、**留 Codex 真库 byte-== gate(正确性门)**:
  ① industry_membership LATERAL `ORDER BY in_date DESC LIMIT 1` 的 **tie**(unique 含 source → 同股同 in_date
     多 industry/source 可并存 → 两路独立查可分歧选行);
  ② 大小写:Path B `=ANY(upper'd)` 依赖 DB 存 uppercase、Path A 两侧归一(DB 若有非 uppercase 则 Path B 漏)。
**勿据此测断言「两路整体等价」**——整体等价待 Codex gate。
"""
from __future__ import annotations

from datetime import date

import pytest

from src.repositories import risk_model_repository as rmr
from src.repositories.risk_model_repository_parts import factor_exposures  # B1 拆分:load_exposure_panel_context 落此 part,fetch_all mock 靶随之

pytestmark = pytest.mark.unit

AS_OF = date(2026, 6, 26)


def _row(ts_code, mcap, ind_code, ind_name, *, with_trade_date=False):
    base = {"ts_code": ts_code, "mcap": mcap, "industry_code": ind_code, "industry_name": ind_name}
    return {"trade_date": AS_OF, **base} if with_trade_date else base


# 真值:含 NULL industry(300750.SZ)一行
_TRUTH = [
    ("000001.SZ", 1000.0, "801780", "银行"),
    ("600000.SH", 2000.0, "801780", "银行"),
    ("300750.SZ", 3000.0, None, None),
]
_EXPECTED = {
    "000001.SZ": {"mcap": 1000.0, "industry_code": "801780", "industry_name": "银行"},
    "600000.SH": {"mcap": 2000.0, "industry_code": "801780", "industry_name": "银行"},
    "300750.SZ": {"mcap": 3000.0, "industry_code": None, "industry_name": None},
}


def test_two_paths_build_identical_dict(monkeypatch):
    truth_codes = [c for c, *_ in _TRUTH]

    # Path A(≥1000):_between 返**全日行**(truth + 一个不在 universe 的 999999.SZ,含 trade_date)→ Python 过滤
    a_rows = [_row(*t, with_trade_date=True) for t in _TRUTH] + [_row("999999.SZ", 9.0, "X", "X", with_trade_date=True)]
    monkeypatch.setattr(factor_exposures, "fetch_all", lambda sql, params: a_rows)
    big_codes = truth_codes + [f"{i:06d}.SZ" for i in range(1000)]  # ≥1000、含 truth、不含 999999
    dict_a = rmr.load_exposure_panel_context(AS_OF, ts_codes=big_codes)

    # Path B(<1000):inline 返**预过滤行**(truth,无 trade_date)
    b_rows = [_row(*t) for t in _TRUTH]
    monkeypatch.setattr(factor_exposures, "fetch_all", lambda sql, params: b_rows)
    dict_b = rmr.load_exposure_panel_context(AS_OF, ts_codes=truth_codes)

    assert dict_a == _EXPECTED  # Path A:Python 过滤 + dict 构造
    assert dict_b == _EXPECTED  # Path B:dict 构造
    assert dict_a == dict_b     # 两路 Python/dict 层逐键 byte-==
    assert "999999.SZ" not in dict_a  # Path A 的 Python 过滤剔除非 universe 行(含 trade_date 列被忽略)


def test_dup_code_last_write_wins_identical_both_paths(monkeypatch):
    # PK (ts_code, trade_date) 现实保证单日单行(无 dup);此为**防御**:若真有 dup,两路同 comprehension
    # → 同序 last-write-wins(末行胜),两路一致。
    dup_a = [_row("000001.SZ", 1.0, "A", "A", with_trade_date=True), _row("000001.SZ", 2.0, "B", "B", with_trade_date=True)]
    dup_b = [_row("000001.SZ", 1.0, "A", "A"), _row("000001.SZ", 2.0, "B", "B")]

    monkeypatch.setattr(factor_exposures, "fetch_all", lambda sql, params: dup_a)
    dict_a = rmr.load_exposure_panel_context(AS_OF, ts_codes=["000001.SZ"] + [f"{i:06d}.SZ" for i in range(1000)])
    monkeypatch.setattr(factor_exposures, "fetch_all", lambda sql, params: dup_b)
    dict_b = rmr.load_exposure_panel_context(AS_OF, ts_codes=["000001.SZ"])

    assert dict_a == dict_b == {"000001.SZ": {"mcap": 2.0, "industry_code": "B", "industry_name": "B"}}  # 末行胜、两路同
