"""industry_membership tie-break(裁定包 2026-07-09)。

同 (ts_code, level) 多条在册(out_date IS NULL·uq 含 source/in_date 允许并存)时取行必须确定:
显式源优先级表 → 同源 in_date 最新 → 仍平取主键序;tie 发生 log 计数(不静默)。
"""
from __future__ import annotations

import inspect
import logging

import pytest

import src.services.stock.stock_metadata_service as sms

pytestmark = pytest.mark.unit


def test_lateral_deterministic_order_three_keys():
    lateral = sms._membership_lateral(1)
    assert "im.level = 1" in lateral and "im.out_date IS NULL" in lateral
    order = lateral[lateral.index("ORDER BY") :]
    # 三级排序:源优先级 → in_date 最新 → 主键序(全排序=同数据恒同行)
    assert "CASE im.source WHEN 'tushare:index_member_all' THEN 0 ELSE 9 END" in order
    assert "im.in_date DESC NULLS LAST" in order and "im.id" in order
    assert "LIMIT 1" in lateral
    assert "COUNT(*) OVER () AS dup_n" in lateral  # tie 检测随行带出(零额外查询)


def test_enriched_select_uses_lateral_not_bare_join():
    sql = sms._ENRICHED_METADATA_SELECT
    assert sql.count("LEFT JOIN LATERAL") == 3  # 三级全走 LATERAL
    assert "LEFT JOIN industry_membership im1" not in sql  # 裸 JOIN(取行任意)已退役


def test_tie_logged_not_silent_and_counters_stripped(caplog):
    record = {"ts_code": "000001.SZ", "sw_industry_l1": "银行", "_im1_dup": 2, "_im2_dup": 1, "_im3_dup": None}
    with caplog.at_level(logging.WARNING):
        out = sms._pop_membership_tie_counters(record)
    assert any("industry_membership tie" in r.message for r in caplog.records)  # 不静默
    assert "_im1_dup" not in out and "_im2_dup" not in out and "_im3_dup" not in out  # 内部列不进响应 shape
    assert out["sw_industry_l1"] == "银行"


def test_no_tie_no_log(caplog):
    record = {"ts_code": "000001.SZ", "_im1_dup": 1, "_im2_dup": 1, "_im3_dup": 1}
    with caplog.at_level(logging.WARNING):
        sms._pop_membership_tie_counters(record)
    assert not [r for r in caplog.records if "industry_membership tie" in r.message]


def test_read_paths_wired_to_counter_strip():
    # 两个读点(单查/批量)都过 strip——防未来读点漏接内部列泄进 API shape
    assert "_pop_membership_tie_counters" in inspect.getsource(sms.get_stock_metadata)
    assert "_pop_membership_tie_counters" in inspect.getsource(sms.get_stock_metadata_map)
