from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from src.services.fundamental import fundamental_incremental_service as fundamental_service


pytestmark = pytest.mark.unit


class _VipClient:
    def __init__(self, rows: list[dict]):
        self.rows = rows

    def income_vip_by_ann_date(self, ann_date: date) -> list[dict]:
        assert ann_date == date(2025, 4, 30)
        return self.rows


class _Store:
    def __init__(self) -> None:
        self.income_rows: list[dict] = []

    def upsert_income_statements(self, rows: list[dict]) -> int:
        self.income_rows = rows
        return len(rows)


def test_vip_ann_date_sync_preserves_vintages_and_dedupes_exact_key(monkeypatch) -> None:
    store = _Store()
    monkeypatch.setattr(fundamental_service, "_FUNDAMENTAL_STORE", store)
    client = _VipClient(
        [
            {
                "ts_code": "000001.SZ",
                "end_date": "20250331",
                "ann_date": "20250430",
                "update_flag": "0",
                "report_type": "1",
                "n_income": "100.00",
                "oper_cost": "60.00",
                "sell_exp": "8.00",
                "admin_exp": "4.00",
            },
            {
                "ts_code": "000001.SZ",
                "end_date": "20250331",
                "ann_date": "20250515",
                "update_flag": "1",
                "report_type": "1",
                "n_income": "125.50",
                "oper_cost": "62.00",
                "sell_exp": "8.20",
                "admin_exp": "4.30",
            },
            {
                "ts_code": "000001.SZ",
                "end_date": "20250331",
                "ann_date": "20250430",
                "update_flag": "1",
                "report_type": "1",
                "n_income": "120.50",
                "oper_cost": "61.00",
                "sell_exp": "8.10",
                "admin_exp": "4.20",
            },
            {
                "ts_code": "000002.SZ",
                "end_date": "20250331",
                "ann_date": "20250430",
                "update_flag": "0",
                "report_type": "1",
                "n_income": "30.00",
                "oper_cost": "20.00",
                "sell_exp": "3.00",
                "admin_exp": "2.00",
            },
        ]
    )

    result = fundamental_service.sync_fundamental_vip_dataset_by_ann_date(
        dataset="income_statements",
        ann_date=date(2025, 4, 30),
        client=client,  # type: ignore[arg-type]
    )

    assert result["rows_fetched"] == 4
    assert result["rows_after_vintage_key_dedupe"] == 3
    assert result["rows_written"] == 3
    versions = {(row["ts_code"], row["ann_date"]): row for row in store.income_rows}
    assert versions[("000001.SZ", date(2025, 4, 30))]["n_income"] == Decimal("120.50")
    assert versions[("000001.SZ", date(2025, 4, 30))]["oper_cost"] == Decimal("61.00")
    assert versions[("000001.SZ", date(2025, 4, 30))]["sell_exp"] == Decimal("8.10")
    assert versions[("000001.SZ", date(2025, 4, 30))]["admin_exp"] == Decimal("4.20")
    assert versions[("000001.SZ", date(2025, 5, 15))]["n_income"] == Decimal("125.50")
    assert versions[("000001.SZ", date(2025, 4, 30))]["update_flag"] == "1"
    assert result["store_key"] == "(ts_code,end_date,ann_date,report_type)"


class _PeriodVipClient:
    def income_vip_by_period(self, period: date) -> list[dict]:
        assert period == date(2025, 3, 31)
        return [
            {
                "ts_code": "000001.SZ",
                "end_date": "20250331",
                "ann_date": "20250430",
                "update_flag": "0",
                "report_type": "1",
                "n_income": "100.00",
            }
        ]


def test_vip_period_backfill_dataset_keeps_vintage_key(monkeypatch) -> None:
    store = _Store()
    monkeypatch.setattr(fundamental_service, "_FUNDAMENTAL_STORE", store)

    result = fundamental_service.sync_fundamental_vip_dataset_by_period(
        dataset="income_statements",
        period=date(2025, 3, 31),
        client=_PeriodVipClient(),  # type: ignore[arg-type]
    )

    assert result["rows_fetched"] == 1
    assert result["rows_after_vintage_key_dedupe"] == 1
    assert result["store_key"] == "(ts_code,end_date,ann_date,report_type)"
    assert store.income_rows[0]["ann_date"] == date(2025, 4, 30)


class _DisclosureClient:
    def disclosure_date_by_period(self, end_date: date) -> list[dict]:
        assert end_date == date(2025, 3, 31)
        return [
            {"ts_code": "000001.SZ"},
            {"ts_code": "000002.SZ"},
            {"ts_code": "not-a-stock"},
        ]


def test_disclosure_coverage_uses_disclosure_denominator_and_pit_numerator(monkeypatch) -> None:
    counts = {
        "financial_indicators": 2,
        "income_statements": 1,
        "balance_sheets": 2,
        "cashflow_statements": 0,
    }

    def fake_fetch_all(sql: str, params: dict) -> list[dict]:
        assert params["end_date"] == date(2025, 3, 31)
        assert params["as_of_date"] == date(2025, 5, 1)
        assert params["codes"] == ["000001.SZ", "000002.SZ"]
        table = next(name for name in counts if f"FROM {name}" in sql)
        return [{"count": counts[table]}]

    monkeypatch.setattr(fundamental_service, "fetch_all", fake_fetch_all)

    result = fundamental_service.fundamental_disclosure_coverage_for_period(
        end_date=date(2025, 3, 31),
        as_of_date=date(2025, 5, 1),
        client=_DisclosureClient(),  # type: ignore[arg-type]
    )

    assert result["expected_count"] == 2
    assert result["tables"]["financial_indicators"]["coverage_ratio"] == 1.0
    assert result["tables"]["income_statements"]["coverage_ratio"] == 0.5
    assert result["tables"]["cashflow_statements"]["coverage_ratio"] == 0.0
    assert result["min_coverage_ratio"] == 0.0
    assert "ann_date <= as_of_date" in result["pit"]
