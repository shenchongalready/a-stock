from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from src.services.fundamental import fundamental_gap_backfill_service as service
from src.services.data_sync.task_handlers import known_task_types

pytestmark = pytest.mark.unit


def test_filter_and_select_prefers_update_flag_one_and_pit_window() -> None:
    rows = [
        {
            "ts_code": "000001.SZ",
            "end_date": "20221231",
            "ann_date": "20230310",
            "update_flag": "0",
            "total_revenue": "100",
            "revenue": "90",
        },
        {
            "ts_code": "000001.SZ",
            "end_date": "20221231",
            "ann_date": "20230310",
            "update_flag": "1",
            "total_revenue": "101",
        },
        {
            "ts_code": "000001.SZ",
            "end_date": "20230630",
            "ann_date": "20230830",
            "update_flag": "1",
            "total_revenue": "102",
        },
        {
            "ts_code": "000002.SZ",
            "end_date": "20211231",
            "ann_date": None,
            "update_flag": "1",
            "total_revenue": "103",
        },
    ]

    selected = service._filter_and_select(rows)

    assert len(selected) == 1
    assert selected[0]["ts_code"] == "000001.SZ"
    assert selected[0]["end_date"] == "20221231"
    assert selected[0]["update_flag"] == "1"
    assert selected[0]["total_revenue"] == "101"


def test_payload_keeps_ann_date_and_converts_decimal_values() -> None:
    payload = service._payload(
        "cashflow_statements",
        {
            "ts_code": "000001.SZ",
            "end_date": "20220331",
            "ann_date": "20220429",
            "report_type": "1",
            "n_cashflow_act": "123.45",
            "n_cashflow_inv_act": "",
            "n_cash_flows_fnc_act": None,
            "c_fr_sale_sg": "99",
            "free_cashflow": "bad-number",
        },
    )

    assert payload["end_date"] == date(2022, 3, 31)
    assert payload["ann_date"] == date(2022, 4, 29)
    assert payload["n_cashflow_act"] == Decimal("123.45")
    assert payload["n_cashflow_inv_act"] is None
    assert payload["n_cash_flows_fnc_act"] is None
    assert payload["c_fr_sale_sg"] == Decimal("99")
    assert payload["free_cashflow"] is None


def test_prepare_units_use_fixed_group_and_audit_metadata(monkeypatch) -> None:
    captured: dict[str, object] = {}

    def fake_prepare_sync_units(*, group_key, units, task_run_id):
        captured["group_key"] = group_key
        captured["units"] = units
        captured["task_run_id"] = task_run_id
        return {"group_key": group_key, "planned": len(units), "inserted": len(units), "counts": {}}

    monkeypatch.setattr(service, "_target_codes", lambda: ["000001.SZ"])
    monkeypatch.setattr(service, "prepare_sync_units", fake_prepare_sync_units)
    # prepare 后还调 requeue_failed_units(真库 UPDATE)——本测试不关心、mock 掉(哨兵下须 mock)
    monkeypatch.setattr(service, "requeue_failed_units", lambda **kwargs: {"requeued": 0})

    result = service.prepare_fundamental_gap_backfill(task_run_id=42)

    units = captured["units"]
    assert result["group_key"] == service.FUNDAMENTAL_GAP_GROUP_KEY
    assert captured["group_key"] == service.FUNDAMENTAL_GAP_GROUP_KEY
    assert captured["task_run_id"] == 42
    assert isinstance(units, list)
    assert len(units) == 4
    assert {unit["dataset"] for unit in units} == set(service.FUNDAMENTAL_GAP_DATASETS)
    assert all(unit["idempotency_key"].startswith(service.FUNDAMENTAL_GAP_GROUP_KEY) for unit in units)
    assert all("updateflag1" in unit["idempotency_key"] for unit in units)
    assert all(unit["metadata"]["update_flag_rule"].startswith("prefer update_flag=1") for unit in units)
    assert all("restatement_vintage" in unit["metadata"] for unit in units)


def test_fundamental_gap_backfill_task_registered() -> None:
    assert "fundamental.gap_backfill" in known_task_types()
