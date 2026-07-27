"""DT-SEATS-SUFFIX-FIX · code_to_ts_code 补北交所 920/沪 B 900 + seats 优先 SECUCODE 原后缀。无真库。"""
from __future__ import annotations

import pytest

from src.services.providers.eastmoney_zt_pool_service import code_to_ts_code
import src.services.providers.eastmoney_dragon_tiger_seats_service as seats

pytestmark = pytest.mark.unit


@pytest.mark.parametrize(
    "code, expected",
    [
        ("920367", "920367.BJ"),  # 北交所新主板段(首位 9)→BJ、非默认 SZ
        ("838171", "838171.BJ"),  # 北交所 8 开头→BJ
        ("430047", "430047.BJ"),  # 北交所 4 开头→BJ
        ("900926", "900926.SH"),  # 沪 B(首位 9)→SH、非默认 SZ
        ("600519", "600519.SH"),  # 沪主板→SH
        ("000001", "000001.SZ"),  # 深主板→SZ
        ("300750", "300750.SZ"),  # 创业板→SZ
        ("200011", "200011.SZ"),  # 深 B(首位 2)→默认 SZ、不动
    ],
)
def test_code_to_ts_code_suffix(code, expected):
    assert code_to_ts_code(code) == expected


def test_code_to_ts_code_keeps_existing_suffix():
    assert code_to_ts_code("920367.BJ") == "920367.BJ"  # 已带后缀原样(大写)
    assert code_to_ts_code("600519.sh") == "600519.SH"


def test_seats_row_prefers_secucode_suffix():
    # 东财 SECUCODE 已带合法 .BJ → 直接用、不 split 剥掉重推
    assert seats._row_ts_code({"SECUCODE": "920367.BJ", "OPERATEDEPT_NAME": "x"}) == "920367.BJ"
    assert seats._row_ts_code({"SECUCODE": "900926.SH"}) == "900926.SH"


def test_seats_row_falls_back_when_no_suffix():
    # 仅 SECURITY_CODE(无后缀)→ 走 code_to_ts_code 规则兜底(920→BJ)
    assert seats._row_ts_code({"SECURITY_CODE": "920367"}) == "920367.BJ"
    assert seats._row_ts_code({"SECURITY_CODE": "600519"}) == "600519.SH"


def test_seats_row_illegal_suffix_falls_back():
    # 非法后缀 .XX → 剥基码走规则(不盲信)
    assert seats._row_ts_code({"SECUCODE": "920367.XX"}) == "920367.BJ"


def test_seats_row_empty():
    assert seats._row_ts_code({}) == ""
    assert seats._row_ts_code({"SECUCODE": ""}) == ""


def test_by_date_stores_bj_from_secucode(monkeypatch):
    # 端到端:带 SECUCODE=920367.BJ 的 raw row → 分组存 .BJ(非污染成 .SZ)
    def fake_dc(report, *, page_number=1, **kwargs):
        if "BUY" in report:
            return {"result": {"pages": 1, "data": [
                {"SECUCODE": "920367.BJ", "SECURITY_CODE": "920367", "OPERATEDEPT_NAME": "游资A", "BUY": 3e7, "OPERATEDEPT_CODE": "9"},
            ]}}
        return {"result": {"pages": 1, "data": []}}

    monkeypatch.setattr(seats, "eastmoney_datacenter", fake_dc)
    out = seats.fetch_seats_by_date("2026-06-30")
    assert "920367.BJ" in out  # 北交所后缀正确、未落 .SZ
    assert out["920367.BJ"]["buy"][0]["seat_name"] == "游资A"
