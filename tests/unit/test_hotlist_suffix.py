"""HOTLIST-SUFFIX-FIX · _market_to_suffix 首位 9 两段:920 北交所新主板→BJ + 900 沪B→SH(此前漏判落默认深市)。

约定对齐 eastmoney_zt_pool_service.code_to_ts_code(DT-SEATS 修法:920→BJ)。
"""
from __future__ import annotations

import pytest

from src.services.providers.ths_hot_service import _market_to_suffix

pytestmark = pytest.mark.unit


def test_920_new_bj_segment():
    assert _market_to_suffix(0, "920008") == "BJ"  # 北交所新主板段·首位 9 ≠ 深市


def test_900_sh_b_segment():
    assert _market_to_suffix(0, "900948") == "SH"  # 沪 B·首位 9 ≠ 深市(架构师 amend 裁定)


def test_old_bj_segments_preserved():
    assert _market_to_suffix(0, "830799") == "BJ"
    assert _market_to_suffix(0, "870436") == "BJ"


def test_market_flag_fast_path_preserved():
    assert _market_to_suffix(17, "600519") == "SH"
    assert _market_to_suffix(33, "000858") == "SZ"


def test_prefix_heuristics_preserved():
    assert _market_to_suffix(22, "600519") == "SH"
    assert _market_to_suffix(22, "688981") == "SH"
    assert _market_to_suffix(0, "510300") == "SH"  # 5 段 ETF
    assert _market_to_suffix(22, "000001") == "SZ"  # 默认深市兜底不变
    assert _market_to_suffix(0, "300308") == "SZ"


def test_zt_pool_convention_alignment():
    # 两处 900/920 判定必须同向(约定单一真相:DT-SEATS 修法)
    from src.services.providers.eastmoney_zt_pool_service import code_to_ts_code

    assert code_to_ts_code("920008") == "920008.BJ"
    assert _market_to_suffix(0, "920008") == "BJ"
    assert code_to_ts_code("900948") == "900948.SH"
    assert _market_to_suffix(0, "900948") == "SH"
