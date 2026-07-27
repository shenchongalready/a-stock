"""FUND-SCORE-WRITEPATH-STALE-001 回归守卫(A 型纯逻辑、无真库)。

069 扩列后 upsert value_columns 增了 oper_cost/sell_exp/admin_exp(income)、total_cur_assets/total_cur_liab/
undistr_porfit/surplus_rese/fix_assets(balance)、depr_fa_coga_dpba(cashflow),但 legacy sync_*(fundamental_service)
与 gap _payload(fundamental_gap_backfill_service)行构造器未跟上 → _upsert_statement 绑 `:col` 时缺参数崩,单测又只验
payload dict、不打 upsert → 未覆盖。此处静态挡复发:

① 三 sync 写路径 + 三 gap 分支:builder 产出 dict 的键 ⊇ 对应 upsert 的 value_columns(截真实 value_columns 比对、
   非硬编码 → store 再扩列而 builder 漏跟时立刻红)。
② defensive:_vintage_payload 给缺失 value_columns 补 None(未来再漏列降级写 NULL、不缺绑定崩),已填值保留;
   不传 value_columns 时行为不变(financial_indicators 等旧 caller 不受影响)。
"""
from __future__ import annotations

from datetime import date

import pytest

from src.repositories.fundamental_store import FundamentalStore, _vintage_payload
from src.services.fundamental import fundamental_service
from src.services.fundamental.fundamental_gap_backfill_service import _payload

pytestmark = pytest.mark.unit


class _FakeClient:
    """三大报表接口各返一行**仅含主键**(不含任何 value 列)——最严苛:builder 必须自补齐全 value_columns。"""

    def get_income(self, **kwargs):
        return [{"ts_code": "000001.SZ", "end_date": "20260331", "ann_date": "20260430"}]

    def get_balance_sheet(self, **kwargs):
        return [{"ts_code": "000001.SZ", "end_date": "20260331", "ann_date": "20260430"}]

    def get_cashflow(self, **kwargs):
        return [{"ts_code": "000001.SZ", "end_date": "20260331", "ann_date": "20260430"}]


def _value_columns_for(monkeypatch, table: str) -> set[str]:
    """截 _upsert_statement 拿某表真实 value_columns(store 里内联、不打真库)。"""
    cap: dict[str, set[str]] = {}
    monkeypatch.setattr(
        FundamentalStore,
        "_upsert_statement",
        lambda self, *, table, value_columns, rows: cap.setdefault("vc", set(value_columns)) or 0,
    )
    store = FundamentalStore()
    row = [{"ts_code": "000001.SZ", "end_date": date(2026, 3, 31), "ann_date": date(2026, 4, 30)}]
    caller = {
        "income_statements": store.upsert_income_statements,
        "balance_sheets": store.upsert_balance_sheets,
        "cashflow_statements": store.upsert_cashflow_statements,
    }[table]
    caller(row)
    return cap["vc"]


@pytest.mark.parametrize(
    "sync_name",
    ["sync_income", "sync_balance_sheet", "sync_cashflow"],
)
def test_sync_builder_covers_all_upsert_value_columns(monkeypatch, sync_name):
    # 一次 sync 同时截到(value_columns, builder 产出 rows) → 断 builder 键 ⊇ value_columns(缺则会缺绑定崩)。
    cap: dict = {}

    def fake_upsert(self, *, table, value_columns, rows):
        cap["value_columns"] = set(value_columns)
        cap["rows"] = rows
        return len(rows)

    monkeypatch.setattr(FundamentalStore, "_upsert_statement", fake_upsert)
    monkeypatch.setattr(fundamental_service.config_service, "make_system_tushare_client", lambda: _FakeClient())

    getattr(fundamental_service, sync_name)("000001.SZ")

    builder_keys = set(cap["rows"][0].keys())
    missing = cap["value_columns"] - builder_keys
    assert not missing, f"{sync_name} builder 缺 upsert value 列 {sorted(missing)}(会缺绑定崩)"


@pytest.mark.parametrize(
    "table",
    ["income_statements", "balance_sheets", "cashflow_statements"],
)
def test_gap_payload_covers_all_upsert_value_columns(monkeypatch, table):
    value_columns = _value_columns_for(monkeypatch, table)
    keys = set(_payload(table, {"ts_code": "000001.SZ", "end_date": "20260331", "ann_date": "20260430"}).keys())
    missing = value_columns - keys
    assert not missing, f"gap _payload({table}) 缺 upsert value 列 {sorted(missing)}(会缺绑定崩)"


def test_vintage_payload_fills_missing_value_columns_with_none():
    # builder 漏列降级:_vintage_payload 给缺失 value_columns 补 None(不缺绑定崩),已填值保留。
    rows = [{"ts_code": "000001.SZ", "end_date": date(2026, 3, 31), "ann_date": date(2026, 4, 30), "total_revenue": 100}]
    value_columns = ["total_revenue", "oper_cost", "sell_exp", "admin_exp"]

    payload = _vintage_payload(rows, value_columns=value_columns)

    assert set(value_columns) <= set(payload[0].keys())  # 全 value 列在 → 不会缺绑定
    assert payload[0]["oper_cost"] is None and payload[0]["sell_exp"] is None  # 缺列降级为 None
    assert payload[0]["total_revenue"] == 100  # 已填值保留


def test_vintage_payload_without_value_columns_is_unchanged():
    # 不传 value_columns:行为不变(financial_indicators 硬编码 caller 不受影响、不凭空塞列)。
    rows = [{"ts_code": "000001.SZ", "end_date": date(2026, 3, 31), "ann_date": date(2026, 4, 30), "roe": 8.0}]
    payload = _vintage_payload(rows)
    assert payload[0]["roe"] == 8.0
    assert "oper_cost" not in payload[0]
