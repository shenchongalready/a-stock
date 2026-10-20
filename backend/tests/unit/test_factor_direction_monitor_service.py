from __future__ import annotations

from datetime import date, timedelta

import pytest

from src.api import analytics_routes
from src.services.factor import factor_direction_monitor_service as service
from src.services.data_sync.task_handlers import get_task_handler
from src.services.task_handler_parts import quant


pytestmark = pytest.mark.unit


def _factor_rows() -> list[dict[str, object]]:
    start = date(2026, 5, 20)
    rows: list[dict[str, object]] = []
    for idx in range(21):
        trade_date = start + timedelta(days=idx)
        rows.append({"trade_date": trade_date, "factor": "style:beta", "ret": 0.001 + idx * 0.0001})
        rows.append({"trade_date": trade_date, "factor": "style:momentum", "ret": -0.0002 + idx * 0.00005})
    return rows


def _exposure_rows(trade_date: date) -> list[dict[str, object]]:
    weights = {"000001.SZ": 1.0, "000002.SZ": 5.0, "000003.SZ": 10.0}
    size_values = {"000001.SZ": -2.0, "000002.SZ": 0.0, "000003.SZ": -1.0}
    beta_values = {"000001.SZ": -2.0, "000002.SZ": 0.0, "000003.SZ": 1.0}
    rows: list[dict[str, object]] = []
    for code in weights:
        rows.append({"trade_date": trade_date, "ts_code": code, "factor": "size", "value": size_values[code]})
        rows.append({"trade_date": trade_date, "ts_code": code, "factor": "beta", "value": beta_values[code]})
    return rows


def _context_rows(trade_date: date) -> list[dict[str, object]]:
    return [
        {"trade_date": trade_date, "ts_code": "000001.SZ", "mcap": 1.0, "industry_code": "801010.SI"},
        {"trade_date": trade_date, "ts_code": "000002.SZ", "mcap": 5.0, "industry_code": "801010.SI"},
        {"trade_date": trade_date, "ts_code": "000003.SZ", "mcap": 10.0, "industry_code": "801010.SI"},
    ]


def test_fd4_build_report_uses_persisted_rows_and_cap_weighted_verdict(monkeypatch: pytest.MonkeyPatch) -> None:
    as_of = date(2026, 6, 16)

    def fake_fetch_val(sql: str, params: dict | None = None):
        if "factor_returns" in sql:
            return as_of
        if "factor_exposures" in sql:
            return as_of
        raise AssertionError(sql)

    monkeypatch.setattr(service, "fetch_val", fake_fetch_val)
    monkeypatch.setattr(service, "fetch_all", lambda sql, params=None: _factor_rows())
    monkeypatch.setattr(service.risk_model_repository, "factor_exposures_between", lambda **kwargs: _exposure_rows(as_of))
    monkeypatch.setattr(service.risk_model_repository, "load_exposure_panel_context_between", lambda **kwargs: _context_rows(as_of))

    report = service.build_factor_direction_monitor_report(as_of=as_of)

    assert report["status"] == "ok"
    assert report["display_contract"]["cumulative_return_basis"] == "arithmetic_sum"
    beta_1y = report["direction_report"]["factors"]["beta"]["windows"]["1y"]
    assert beta_1y["status"] == "ok"
    assert beta_1y["cumulative_return"] == pytest.approx(sum(row["ret"] for row in _factor_rows() if row["factor"] == "style:beta"))
    assert report["economic_explanation"]["beta"]["implementation_review_status"] == "not_escalated"
    orthogonality = report["orthogonality_verdict"]
    assert orthogonality["primary_metric"] == "cap_weighted_exposure_correlation"
    assert orthogonality["status"] == "ok"
    assert orthogonality["cap_weighted"]["suspect_pairs"] == []
    assert abs(orthogonality["diagnostic_equal_weighted"]["matrix"]["beta"]["size"]) > 0.5
    assert orthogonality["cap_weighted"]["matrix"]["beta"]["size"] == pytest.approx(0.0, abs=1e-12)
    assert report["provenance"]["prediction"] is False
    assert report["provenance"]["execution"] is False


def test_fd4_save_snapshot_records_read_only_contract(monkeypatch: pytest.MonkeyPatch) -> None:
    captured: dict[str, object] = {}

    def fake_returning(sql: str, params: dict[str, object]):
        captured["sql"] = sql
        captured["params"] = params
        return {
            "id": 12,
            "as_of": params["as_of"],
            "status": params["status"],
            "direction_report": params["direction_report"],
            "economic_explanation": params["economic_explanation"],
            "orthogonality_verdict": params["orthogonality_verdict"],
            "report_snapshot": params["report_snapshot"],
            "missing": params["missing"],
            "provenance": params["provenance"],
            "execution_guard": params["execution_guard"],
            "audit_id": params["audit_id"],
            "read_only": True,
            "execution_status": "READ_ONLY_NOT_EXECUTABLE",
        }

    monkeypatch.setattr(service, "fetch_one_returning", fake_returning)
    report = {
        "status": "ok",
        "as_of": "2026-06-16",
        "direction_report": {"factors": {"beta": {"windows": {}}}},
        "economic_explanation": {"beta": {"classification": "sample_positive"}},
        "orthogonality_verdict": {"status": "ok", "primary_metric": "cap_weighted_exposure_correlation"},
        "missing": {},
        "provenance": {"prediction": False, "execution": False},
    }

    row = service.save_factor_direction_monitor_snapshot(report=report)

    assert "ON CONFLICT (audit_id)" in str(captured["sql"])
    assert captured["params"]["audit_id"] == "factor_direction_monitor:2026-06-16"
    assert row["read_only"] is True
    assert row["execution_status"] == "READ_ONLY_NOT_EXECUTABLE"
    assert row["execution_guard"]["read_only"] is True
    assert row["orthogonality_verdict"]["primary_metric"] == "cap_weighted_exposure_correlation"
    assert row["provenance"]["prediction"] is False


def test_fd4_latest_route_is_read_only_and_returns_404_when_missing(monkeypatch: pytest.MonkeyPatch) -> None:
    snapshot = {"id": 1, "as_of": date(2026, 6, 16), "read_only": True}
    monkeypatch.setattr(analytics_routes, "get_latest_factor_direction_monitor_snapshot", lambda: snapshot)
    assert analytics_routes.analytics_factor_direction_monitor_latest_api()["data"] == snapshot

    monkeypatch.setattr(analytics_routes, "get_latest_factor_direction_monitor_snapshot", lambda: None)
    with pytest.raises(analytics_routes.HTTPException) as exc_info:
        analytics_routes.analytics_factor_direction_monitor_latest_api()
    assert exc_info.value.status_code == 404
    assert exc_info.value.detail == "factor direction monitor snapshot not found"


def test_direction_monitor_task_keeps_insufficient_data_honest(monkeypatch: pytest.MonkeyPatch) -> None:
    handler = get_task_handler("factor.direction_monitor")
    assert handler is not None
    monkeypatch.setattr(quant, "update_task_progress", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(
        quant,
        "build_factor_direction_monitor_report",
        lambda **_kwargs: {"status": "insufficient_data", "as_of": None, "missing": {"factor_returns": "missing"}},
    )
    monkeypatch.setattr(
        quant,
        "save_factor_direction_monitor_snapshot",
        lambda **_kwargs: pytest.fail("insufficient report must not fabricate a persisted snapshot"),
    )
    result = handler(91, {})
    assert result == {
        "status": "insufficient_data",
        "as_of": None,
        "missing": {"factor_returns": "missing"},
        "persisted": False,
        "execution_status": "READ_ONLY_NOT_EXECUTABLE",
    }


def test_direction_monitor_task_persists_only_read_only_snapshot(monkeypatch: pytest.MonkeyPatch) -> None:
    handler = get_task_handler("factor.direction_monitor")
    assert handler is not None
    monkeypatch.setattr(quant, "update_task_progress", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(
        quant,
        "build_factor_direction_monitor_report",
        lambda **_kwargs: {"status": "ok", "as_of": "2026-09-01", "missing": {}},
    )
    monkeypatch.setattr(
        quant,
        "save_factor_direction_monitor_snapshot",
        lambda **_kwargs: {"id": 72, "execution_status": "READ_ONLY_NOT_EXECUTABLE"},
    )
    result = handler(92, {})
    assert result["persisted"] is True
    assert result["snapshot_id"] == 72
    assert result["read_only"] is True
    assert result["execution_status"] == "READ_ONLY_NOT_EXECUTABLE"
