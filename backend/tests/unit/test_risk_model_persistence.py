from __future__ import annotations

import json
from datetime import date, timedelta

import pytest

from src.repositories import risk_model_repository
from src.repositories.risk_model_repository_parts import estimation_panel, factor_exposures, specific  # B1 拆分:内部 dep(_bulk_upsert/fetch_all/_latest_table_date)mock 靶随函数落各 part
from src.quant.risk_model.regression import align_lagged_exposure_returns, cross_section_factor_returns
from src.quant.risk_model.risk import factor_covariance, specific_risk
from src.services.factor import risk_model_service
from src.services.factor.risk_model_service_parts import compute as rms_compute, persist as rms_persist, bulk as rms_bulk  # noqa: F401 B2 拆分:mock 靶随被测函数落各 part
from src.services.data_sync.task_handlers import known_task_types


pytestmark = pytest.mark.unit


def test_rm5_task_handler_registered() -> None:
    assert "risk_model.daily_backfill" in known_task_types()
    assert "risk_model.bulk_backfill" in known_task_types()


def test_rm5_factor_exposure_upsert_expands_non_null_styles(monkeypatch: pytest.MonkeyPatch) -> None:
    captured = {}

    def fake_write(**kwargs):
        captured.update(kwargs)
        return len(json.loads(kwargs["params"]["items"]))

    monkeypatch.setattr(factor_exposures, "execute_generation_write", fake_write)

    written = risk_model_repository.upsert_factor_exposures(
        date(2026, 6, 16),
        {
            "rows": [
                {"ts_code": "000001.SZ", "exposures": {"size": 1.2, "beta": None, "momentum": -0.4}},
                {"ts_code": "000002.SZ", "exposures": {"size": 0.3}},
            ]
        },
    )

    assert written == 3
    assert captured["domain"] == factor_exposures.FACTOR_EXPOSURES_DOMAIN
    assert captured["data_as_of"] == date(2026, 6, 16)
    assert json.loads(captured["params"]["items"]) == [
        {"trade_date": "2026-06-16", "ts_code": "000001.SZ", "factor": "size", "value": 1.2},
        {"trade_date": "2026-06-16", "ts_code": "000001.SZ", "factor": "momentum", "value": -0.4},
        {"trade_date": "2026-06-16", "ts_code": "000002.SZ", "factor": "size", "value": 0.3},
    ]


def test_sr2_specific_returns_upsert_payload_and_conflict(monkeypatch: pytest.MonkeyPatch) -> None:
    captured = {}

    def fake_write(**kwargs):
        captured.update(kwargs)
        return len(json.loads(kwargs["params"]["items"]))

    monkeypatch.setattr(specific, "execute_generation_write", fake_write)

    written = risk_model_repository.upsert_specific_returns(
        date(2026, 6, 16),
        [
            {
                "ts_code": "000001.SZ",
                "specific_return": 0.01,
                "predicted_return": 0.02,
                "return": 0.03,
                "industry_code": "801010.SI",
            }
        ],
    )

    assert written == 1
    assert "ON CONFLICT (trade_date, ts_code)" in captured["sql"]
    assert captured["domain"] == specific.SPECIFIC_RETURNS_DOMAIN
    assert captured["data_as_of"] == date(2026, 6, 16)
    assert json.loads(captured["params"]["items"]) == [
        {
            "trade_date": "2026-06-16",
            "ts_code": "000001.SZ",
            "specific_return": 0.01,
            "predicted_return": 0.02,
            "excess_return": 0.03,
            "industry_code": "801010.SI",
        }
    ]


def test_c1_specific_returns_between_filters_window_and_codes(monkeypatch: pytest.MonkeyPatch) -> None:
    captured: dict[str, object] = {}

    def fake_fetch_all(sql, params):
        captured["sql"] = sql
        captured["params"] = params
        return []

    monkeypatch.setattr(specific, "fetch_all", fake_fetch_all)

    result = risk_model_repository.specific_returns_between(
        start_date=date(2026, 6, 1),
        end_date=date(2026, 6, 16),
        ts_codes=["000001.sz"],
    )

    assert result == []
    assert "FROM specific_returns" in str(captured["sql"])
    assert "trade_date BETWEEN :start_date AND :end_date" in str(captured["sql"])
    assert "ts_code = ANY(:ts_codes)" in str(captured["sql"])
    assert captured["params"] == {
        "start_date": date(2026, 6, 1),
        "end_date": date(2026, 6, 16),
        "ts_codes": ["000001.SZ"],
    }


def test_c3_factor_exposures_as_of_uses_latest_point_lookup(monkeypatch: pytest.MonkeyPatch) -> None:
    captured: dict[str, object] = {}

    monkeypatch.setattr(factor_exposures, "_latest_table_date", lambda table, as_of, *, exact: date(2026, 6, 15))

    def fake_fetch_all(sql, params):
        captured["sql"] = sql
        captured["params"] = params
        return []

    monkeypatch.setattr(factor_exposures, "fetch_all", fake_fetch_all)

    result = risk_model_repository.factor_exposures_as_of(date(2026, 6, 16), ts_codes=["000001.sz"], exact=False)

    assert result == []
    assert "trade_date = :target" in str(captured["sql"])
    assert "DISTINCT ON" not in str(captured["sql"])
    assert "trade_date <= :as_of" not in str(captured["sql"])
    assert captured["params"] == {"target": date(2026, 6, 15), "ts_codes": ["000001.SZ"]}


def test_h1_factor_exposures_between_filters_factors_and_codes(monkeypatch: pytest.MonkeyPatch) -> None:
    captured: dict[str, object] = {}

    def fake_fetch_all(sql, params):
        captured["sql"] = sql
        captured["params"] = params
        return []

    monkeypatch.setattr(factor_exposures, "fetch_all", fake_fetch_all)

    result = risk_model_repository.factor_exposures_between(
        start_date=date(2026, 6, 1),
        end_date=date(2026, 6, 16),
        factors=("size", "beta"),
        ts_codes=("000001.sz",),
    )

    assert result == []
    assert "factor = ANY(:factors)" in str(captured["sql"])
    assert "ts_code = ANY(:ts_codes)" in str(captured["sql"])
    assert captured["params"] == {
        "start_date": date(2026, 6, 1),
        "end_date": date(2026, 6, 16),
        "factors": ["size", "beta"],
        "ts_codes": ["000001.SZ"],
    }


def test_h5_persisted_exposure_panel_memo_and_invalidate(monkeypatch: pytest.MonkeyPatch) -> None:
    as_of = date(2026, 6, 15)
    calls = {"exposures": 0, "context": 0}
    risk_model_service._PERSISTED_EXPOSURE_PANEL_CACHE.clear()

    def fake_exposures(day, exact=True):
        calls["exposures"] += 1
        return [{"trade_date": as_of, "ts_code": "000001.SZ", "factor": "size", "value": 1.0}]

    def fake_context(day, ts_codes=None):
        calls["context"] += 1
        return {"000001.SZ": {"mcap": 100.0, "industry_code": "801010.SI"}}

    monkeypatch.setattr(risk_model_repository, "factor_exposures_as_of", fake_exposures)
    monkeypatch.setattr(risk_model_repository, "load_exposure_panel_context", fake_context)
    monkeypatch.setattr(risk_model_repository, "upsert_factor_exposures", lambda day, panel: 1)

    first = risk_model_service._persisted_exposure_panel(as_of)
    second = risk_model_service._persisted_exposure_panel(as_of)

    assert first == second
    assert calls == {"exposures": 1, "context": 1}

    risk_model_service._persist_bulk_exposure_panel(as_of, {"rows": [], "diagnostics": {}})
    third = risk_model_service._persisted_exposure_panel(as_of)

    assert third == first
    assert calls == {"exposures": 2, "context": 2}
    risk_model_service._PERSISTED_EXPOSURE_PANEL_CACHE.clear()


def test_c1_persist_risk_forecast_reads_persisted_specific_window(monkeypatch: pytest.MonkeyPatch) -> None:
    as_of = date(2026, 6, 16)
    captured: dict[str, object] = {}

    monkeypatch.setattr(
        risk_model_repository,
        "factor_returns_history",
        lambda as_of, lookback_days: [
            {"trade_date": date(2026, 6, 15), "factor": "country", "ret": 0.01},
            {"trade_date": as_of, "factor": "country", "ret": 0.02},
        ],
    )
    monkeypatch.setattr(rms_persist, "factor_covariance", lambda rows: {"diagnostics": {"factor_count": 1}, "covariance_rows": []})
    monkeypatch.setattr(risk_model_repository, "upsert_factor_covariance", lambda as_of, result: 0)

    def fake_specific_between(**kwargs):
        captured["specific_between"] = kwargs
        return [{"trade_date": date(2026, 6, 15), "ts_code": "000001.SZ", "specific_return": 0.01}]

    def fail_legacy(as_of):
        raise AssertionError("_specific_return_history should not be called")

    def fake_specific_risk(rows):
        captured["specific_rows"] = rows
        return {"rows": [{"ts_code": "000001.SZ", "variance": 0.01}], "diagnostics": {"count": len(rows)}}

    monkeypatch.setattr(risk_model_repository, "specific_returns_between", fake_specific_between)
    monkeypatch.setattr(rms_persist, "_specific_return_history", fail_legacy)
    monkeypatch.setattr(rms_persist, "specific_risk", fake_specific_risk)
    monkeypatch.setattr(risk_model_repository, "upsert_specific_risk", lambda as_of, result: 1)

    result = risk_model_service.persist_risk_forecast(
        as_of,
        current_specific_returns=[{"ts_code": "000002.SZ", "specific_return": 0.02}],
    )

    assert captured["specific_between"] == {
        "start_date": date(2026, 1, 28),
        "end_date": date(2026, 6, 15),
    }
    assert [row["ts_code"] for row in captured["specific_rows"]] == ["000001.SZ", "000002.SZ"]
    assert result["specific_written"] == 1


def test_rm5_factor_returns_use_persisted_t_minus_1_exposures(monkeypatch: pytest.MonkeyPatch) -> None:
    exposure_date = date(2026, 6, 15)
    return_date = date(2026, 6, 16)
    monkeypatch.setattr(risk_model_repository, "previous_trade_date", lambda as_of: exposure_date)
    monkeypatch.setattr(
        risk_model_repository,
        "factor_exposures_as_of",
        lambda as_of, exact=True: [
            {"trade_date": exposure_date, "ts_code": "000001.SZ", "factor": "size", "value": -1.0},
            {"trade_date": exposure_date, "ts_code": "000002.SZ", "factor": "size", "value": -0.3},
            {"trade_date": exposure_date, "ts_code": "000003.SZ", "factor": "size", "value": 0.4},
            {"trade_date": exposure_date, "ts_code": "000004.SZ", "factor": "size", "value": 1.1},
        ],
    )
    monkeypatch.setattr(
        risk_model_repository,
        "load_exposure_panel_context",
        lambda as_of, ts_codes=None: {
            "000001.SZ": {"mcap": 100.0, "industry_code": "801010.SI"},
            "000002.SZ": {"mcap": 100.0, "industry_code": "801010.SI"},
            "000003.SZ": {"mcap": 100.0, "industry_code": "801010.SI"},
            "000004.SZ": {"mcap": 100.0, "industry_code": "801010.SI"},
        },
    )

    def fake_panel(as_of, include_histories=False):
        return {
            "as_of": return_date.isoformat(),
            "rows": [
                {"ts_code": "000001.SZ", "excess_ret": -0.04},
                {"ts_code": "000002.SZ", "excess_ret": -0.012},
                {"ts_code": "000003.SZ", "excess_ret": 0.016},
                {"ts_code": "000004.SZ", "excess_ret": 0.044},
            ],
        }

    captured = {}
    monkeypatch.setattr(risk_model_repository, "load_fast_return_panel", fake_panel)

    def fake_upsert(as_of, result):
        captured["result"] = result
        return 2

    monkeypatch.setattr(risk_model_repository, "upsert_factor_returns", fake_upsert)
    monkeypatch.setattr(
        rms_persist,
        "_specific_returns_from_persisted",
        lambda as_of: [
            {"ts_code": "000001.SZ", "specific_return": 0.01, "predicted_return": -0.01, "return": 0.0},
            {"ts_code": "000002.SZ", "specific_return": 0.02, "predicted_return": -0.02, "return": 0.0},
        ],
    )
    monkeypatch.setattr(risk_model_repository, "upsert_specific_returns", lambda as_of, rows: captured.setdefault("specific_rows", rows) and len(rows))

    result = risk_model_service.persist_factor_returns(return_date)

    assert result["exposure_as_of"] == "2026-06-15"
    assert result["rows_written"] == 2
    assert result["specific_returns_written"] == 2
    assert [row["ts_code"] for row in captured["specific_rows"]] == ["000001.SZ", "000002.SZ"]
    assert captured["result"]["factor_returns"]["styles"]["size"] == pytest.approx(0.04, abs=1e-12)


def test_c2_daily_unit_uses_staged_bounded_context(monkeypatch: pytest.MonkeyPatch) -> None:
    trade_date = date(2026, 6, 16)
    calls: list[tuple[str, object]] = []

    ok_units: list[tuple[int, int, int, dict[str, object] | None]] = []

    monkeypatch.setattr(
        rms_compute.risk_model_repository,
        "risk_model_daily_input_snapshot",
        lambda day: {
            "trade_date": day.isoformat(),
            "fingerprint": "inputs-v1",
            "dependencies": {
                "ts_daily_quotes": {"row_count": 5},
                "ts_daily_basic": {"row_count": 5},
                "ts_adj_factors": {"row_count": 5},
            },
        },
    )
    monkeypatch.setattr(
        rms_compute.risk_model_repository,
        "risk_model_daily_output_counts",
        lambda _day: {
            "factor_exposures": 7,
            "exposure_universe": 5,
            "factor_returns": 3,
            "factor_covariance": 2,
            "specific_returns": 4,
            "specific_return_universe": 4,
            "specific_risk": 6,
            "specific_risk_universe": 5,
        },
    )

    monkeypatch.setattr(rms_compute, "_cached_bulk_exposure_results", lambda dates: {})
    monkeypatch.setattr(
        rms_compute,
        "assemble_daily_style_exposures_chunked",
        lambda day, **kwargs: calls.append(("exposure_assemble", day)) or {"rows": [{"ts_code": "000001.SZ"}]},
    )
    monkeypatch.setattr(
        rms_compute,
        "_persist_bulk_exposure_panel",
        lambda day, panel: calls.append(("exposure_persist", day)) or {"ok": True, "rows": 5, "rows_written": 7},
    )
    monkeypatch.setattr(
        rms_compute,
        "persist_factor_returns",
        lambda day: calls.append(("returns", day)) or {"rows_written": 3, "specific_returns_written": 4},
    )
    monkeypatch.setattr(
        rms_compute,
        "persist_factor_covariance_forecast",
        lambda day: calls.append(("covariance", day)) or {"covariance_written": 2},
    )
    monkeypatch.setattr(
        rms_compute,
        "persist_specific_risk_chunked",
        lambda day, **kwargs: calls.append(("specific", day)) or {"specific_written": 6, "chunks": 1},
    )
    monkeypatch.setattr(
        rms_compute,
        "mark_unit_ok",
        lambda unit_id, *, rows_fetched=0, rows_written=0, metadata=None: ok_units.append((unit_id, rows_fetched, rows_written, metadata)),
    )

    result = risk_model_service._process_daily_unit({"id": 99, "window_start": trade_date})

    assert result["unit_id"] == 99
    assert result["trade_date"] == "2026-06-16"
    assert result["ok"] is True
    assert result["rows_written"] == 22
    assert result["checkpoint"]["completed_stages"] == [
        "exposures",
        "factor_returns",
        "factor_covariance",
        "specific_risk",
    ]
    assert calls == [
        ("exposure_assemble", trade_date),
        ("exposure_persist", trade_date),
        ("returns", trade_date),
        ("covariance", trade_date),
        ("specific", trade_date),
    ]
    assert ok_units[0][1:3] == (5, 22)
    assert ok_units[0][3]["risk_model_checkpoint"]["status"] == "completed"


def test_rp3_bulk_backfill_preloads_once_and_processes_dates_in_order(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[tuple[str, object]] = []
    start = date(2026, 6, 15)
    end = date(2026, 6, 16)
    units = [
        {"id": 101, "window_start": start},
        {"id": 102, "window_start": end},
    ]

    monkeypatch.setattr(
        rms_compute,
        "prepare_risk_model_daily_units",
        lambda **kwargs: {
            "planned": 2,
            "inserted": 0,
            "target_dates": [start.isoformat(), end.isoformat()],
        },
    )
    monkeypatch.setattr(rms_compute, "_claim_risk_model_daily_units", lambda **kwargs: units)
    monkeypatch.setattr(rms_compute, "_target_unit_status_counts", lambda target_dates: {"OK": 2})

    def fake_preload(**kwargs):
        calls.append(("preload", (kwargs["start_date"], kwargs["end_date"])))
        return {"store": True}

    def fake_exposures(store, dates, *, workers, force=False, force_start=None, force_end=None, progress_callback=None, cancel_check=None):
        calls.append(("exposures", (store, tuple(dates), workers, force, force_start, force_end)))
        return {
            start: {"ok": True, "rows": 4, "rows_written": 40},
            end: {"ok": True, "rows": 5, "rows_written": 50},
        }

    class FakeBatchContext:
        def __init__(self):
            self.specific_rows: list[dict[str, object]] = []

        @classmethod
        def load(cls, first_date, last_date):
            calls.append(("context_load", (first_date, last_date)))
            return cls()

        def persist_factor_returns(self, trade_date):
            calls.append(("returns", trade_date))
            return {"rows_written": 6, "specific_returns": [{"ts_code": "000001.SZ", "specific_return": 0.01}]}

        def specific_returns_result(self, trade_date):
            calls.append(("full_specific", trade_date))
            return [
                {"ts_code": "000001.SZ", "specific_return": 0.01},
                {"ts_code": "000002.SZ", "specific_return": 0.02},
            ]

        def factor_history(self, trade_date):
            return [{"trade_date": trade_date, "factor": "style:size", "ret": 0.01}]

        def specific_history(self, trade_date):
            return list(self.specific_rows)

        def update_specific_rows(self, trade_date, rows):
            self.specific_rows = [{**row, "trade_date": trade_date.isoformat()} for row in rows]
            calls.append(("specific_update", (trade_date, len(rows))))

    def fake_risk(trade_date, *, factor_history=None, specific_history=None, current_specific_returns=None):
        calls.append(("risk", (trade_date, len(factor_history or []), len(specific_history or []), len(current_specific_returns or []))))
        return {"covariance_written": 7, "specific_written": 8}

    ok_units: list[tuple[int, int, int]] = []

    def fake_mark_ok(unit_id, *, rows_fetched=0, rows_written=0, metadata=None):
        ok_units.append((unit_id, rows_fetched, rows_written))
        return {"id": unit_id}

    monkeypatch.setattr(rms_compute, "preload_bulk_estimation_panel_store", fake_preload)
    monkeypatch.setattr(rms_compute, "_BulkRiskBatchContext", FakeBatchContext)
    monkeypatch.setattr(rms_compute, "_bulk_persist_style_exposures", fake_exposures)
    monkeypatch.setattr(rms_compute, "_persist_risk_forecast_from_history", fake_risk)
    monkeypatch.setattr(rms_compute, "mark_unit_ok", fake_mark_ok)
    monkeypatch.setattr(rms_compute, "heartbeat_units", lambda *a, **k: None)  # 真库 UPDATE、本测试不关心(哨兵下须 mock)

    result = risk_model_service.run_risk_model_bulk_backfill(start_date=start, end_date=end, workers=3, force_exposures=True)

    assert result["claimed"] == 2
    assert result["ok"] == 2
    assert calls == [
        ("preload", (start, end)),
        ("exposures", ({"store": True}, (start, end), 3, True, None, None)),
        ("context_load", (start, end)),
        ("returns", start),
        ("full_specific", start),
        ("risk", (start, 1, 0, 1)),
        ("specific_update", (start, 2)),
        ("returns", end),
        ("full_specific", end),
        ("risk", (end, 1, 2, 1)),
        ("specific_update", (end, 2)),
    ]
    assert ok_units == [(101, 4, 61), (102, 5, 71)]


def test_fb2_force_exposure_window_bypasses_cache_only_inside_range(monkeypatch: pytest.MonkeyPatch) -> None:
    first = date(2023, 3, 30)
    forced = date(2023, 3, 31)
    cached = date(2023, 4, 3)
    dates = [first, forced, cached]
    rebuilt: list[date] = []

    monkeypatch.setattr(
        rms_persist,
        "_cached_bulk_exposure_results",
        lambda requested: {
            trade_date: {"as_of": trade_date.isoformat(), "ok": True, "cached": True, "rows": 1, "rows_written": 0}
            for trade_date in requested
        },
    )
    monkeypatch.setattr(rms_persist, "assemble_bulk_style_exposures", lambda store, trade_date: {"rows": [{"ts_code": "000001.SZ"}]})

    def fake_persist(trade_date, panel):
        rebuilt.append(trade_date)
        return {"as_of": trade_date.isoformat(), "ok": True, "cached": False, "rows": 1, "rows_written": 10}

    monkeypatch.setattr(rms_persist, "_persist_bulk_exposure_panel", fake_persist)

    result = risk_model_service._bulk_persist_style_exposures(
        {"store": True},
        dates,
        workers=1,
        force_start=first,
        force_end=forced,
    )

    assert rebuilt == [first, forced]
    assert result[first]["cached"] is False
    assert result[forced]["cached"] is False
    assert result[cached]["cached"] is True


def test_fb2_risk_model_units_claim_by_trade_date(monkeypatch: pytest.MonkeyPatch) -> None:
    captured: dict[str, object] = {}

    def fake_fetch_all(sql, params):
        captured["sql"] = sql
        captured["params"] = params
        return []

    monkeypatch.setattr(estimation_panel, "fetch_all", fake_fetch_all)

    target = date(2026, 9, 2)
    risk_model_repository.claim_risk_model_daily_units(
        group_key="risk-model:daily",
        target_dates=[target],
        limit=25,
        task_run_id=1107,
    )

    assert "ORDER BY window_start ASC, id ASC" in str(captured["sql"])
    assert "window_start = ANY(:target_dates)" in str(captured["sql"])
    assert "status IN ('PENDING', 'FAILED', 'STALE')" in str(captured["sql"])
    assert captured["params"] == {
        "group_key": "risk-model:daily",
        "target_dates": [target],
        "limit": 25,
        "task_run_id": 1107,
    }


def test_risk_model_daily_terminal_counts_are_scoped_to_target(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    target = date(2026, 9, 2)
    seen: dict[str, object] = {}
    monkeypatch.setattr(
        rms_compute,
        "prepare_risk_model_daily_units",
        lambda **kwargs: {
            "planned": 1,
            "inserted": 1,
            "target_dates": [target.isoformat()],
        },
    )
    def claim_target(**kwargs):
        seen["claim"] = kwargs
        return []

    monkeypatch.setattr(rms_compute, "_claim_risk_model_daily_units", claim_target)
    monkeypatch.setattr(
        risk_model_repository,
        "reclaim_expired_risk_model_daily_orphans",
        lambda **kwargs: [],
    )

    def target_counts(target_dates):
        seen["counts"] = target_dates
        return {"RUNNING": 0, "STALE": 0, "OK": 1}

    monkeypatch.setattr(rms_compute, "_target_unit_status_counts", target_counts)

    result = risk_model_service.run_risk_model_daily_backfill(
        start_date=target,
        end_date=target,
        task_run_id=13341,
    )

    assert seen["claim"] == {
        "target_dates": [target],
        "limit": 1,
        "task_run_id": 13341,
    }
    assert seen["counts"] == [target]
    assert result["unit_counts"] == {"RUNNING": 0, "STALE": 0, "OK": 1}


def test_sr2_bulk_context_persists_full_aligned_specific_returns(monkeypatch: pytest.MonkeyPatch) -> None:
    ctx = risk_model_service._BulkRiskBatchContext.__new__(risk_model_service._BulkRiskBatchContext)
    trade_date = date(2026, 6, 16)
    calls: list[tuple[str, object]] = []
    full_specific = [
        {"ts_code": "000001.SZ", "specific_return": 0.01, "predicted_return": 0.02, "return": 0.03},
        {"ts_code": "000002.SZ", "specific_return": 0.02, "predicted_return": 0.01, "return": 0.03},
    ]

    monkeypatch.setattr(
        ctx,
        "factor_returns_result",
        lambda return_date: {
            "return_as_of": return_date.isoformat(),
            "exposure_as_of": "2026-06-15",
            "factor_returns": {"all": {"country": 0.001}, "styles": {}},
            "diagnostics": {"n_obs": 2, "weighted_r2": 0.5},
            "specific_returns": [{"ts_code": "000001.SZ", "specific_return": 0.01}],
        },
    )
    monkeypatch.setattr(ctx, "update_factor_rows", lambda rows: calls.append(("update_factor_rows", rows)))
    monkeypatch.setattr(ctx, "specific_returns_result", lambda return_date: full_specific)
    monkeypatch.setattr(risk_model_repository, "upsert_factor_returns", lambda return_date, result: 1)
    monkeypatch.setattr(
        risk_model_repository,
        "upsert_specific_returns",
        lambda return_date, rows: calls.append(("upsert_specific", rows)) or len(rows),
    )

    result = ctx.persist_factor_returns(trade_date)

    assert result["rows_written"] == 1
    assert result["specific_returns_written"] == 2
    assert result["specific_returns"] == [{"ts_code": "000001.SZ", "specific_return": 0.01}]
    assert calls[1] == ("upsert_specific", full_specific)


def test_rp3_cached_risk_forecast_degrades_when_covariance_history_is_short(monkeypatch: pytest.MonkeyPatch) -> None:
    as_of = date(2021, 2, 2)
    calls: list[tuple[str, object]] = []

    def fake_covariance(rows):
        calls.append(("covariance", len(rows)))
        raise ValueError("not enough factor return history for covariance")

    def fake_specific(rows):
        calls.append(("specific", len(rows)))
        return {"rows": [{"ts_code": "000001.SZ", "variance": 0.01}], "diagnostics": {"status": "ok"}}

    monkeypatch.setattr(rms_persist, "factor_covariance", fake_covariance)
    monkeypatch.setattr(rms_persist, "specific_risk", fake_specific)
    monkeypatch.setattr(risk_model_repository, "upsert_factor_covariance", lambda trade_date, result: 999)
    monkeypatch.setattr(risk_model_repository, "upsert_specific_risk", lambda trade_date, result: 1)

    result = risk_model_service._persist_risk_forecast_from_history(
        as_of,
        factor_history=[
            {"trade_date": date(2021, 2, 1), "factor": "country", "ret": 0.01},
            {"trade_date": date(2021, 2, 2), "factor": "country", "ret": 0.02},
        ],
        specific_history=[],
        current_specific_returns=[{"ts_code": "000001.SZ", "specific_return": 0.01}],
    )

    assert calls == [("covariance", 2), ("specific", 1)]
    assert result["covariance_written"] == 0
    assert result["specific_written"] == 1
    assert result["covariance_factor_count"] is None


def test_cached_risk_forecast_degrades_when_covariance_is_degenerate(monkeypatch: pytest.MonkeyPatch) -> None:
    as_of = date(2023, 11, 2)
    calls: list[tuple[str, object]] = []

    def fake_covariance(rows):
        calls.append(("covariance", len(rows)))
        raise ValueError("degenerate factor covariance forecast: min_diagonal=1e-24")

    def fake_specific(rows):
        calls.append(("specific", len(rows)))
        return {"rows": [{"ts_code": "000001.SZ", "variance": 0.01}], "diagnostics": {"status": "ok"}}

    monkeypatch.setattr(rms_persist, "factor_covariance", fake_covariance)
    monkeypatch.setattr(rms_persist, "specific_risk", fake_specific)
    monkeypatch.setattr(risk_model_repository, "upsert_factor_covariance", lambda trade_date, result: 999)
    monkeypatch.setattr(risk_model_repository, "upsert_specific_risk", lambda trade_date, result: 1)

    result = risk_model_service._persist_risk_forecast_from_history(
        as_of,
        factor_history=[
            {"trade_date": date(2023, 11, 1), "factor": "country", "ret": 0.01},
            {"trade_date": date(2023, 11, 2), "factor": "country", "ret": 0.02},
        ],
        specific_history=[],
        current_specific_returns=[{"ts_code": "000001.SZ", "specific_return": 0.01}],
    )

    assert calls == [("covariance", 2), ("specific", 1)]
    assert result["covariance_written"] == 0
    assert result["specific_written"] == 1
    assert result["covariance_factor_count"] is None


def test_rm6_validation_window_uses_bulk_readers(monkeypatch: pytest.MonkeyPatch) -> None:
    exposure_date = date(2026, 6, 15)
    return_date = date(2026, 6, 16)
    calls: list[tuple[str, object]] = []
    captured: dict[str, object] = {}

    # F5 修②(2026-07-10):日期改由已加载 exposure 行派生——旧全窗扫读点被调即红
    def _fail_exposure_dates(**kwargs):
        raise AssertionError("factor_exposure_dates should not be called (F5 修②·dates derived from rows)")

    monkeypatch.setattr(risk_model_repository, "factor_exposure_dates", _fail_exposure_dates)
    def fake_factor_exposures_between(**kwargs):
        captured["factor_exposures_between"] = kwargs
        return [
            {"trade_date": exposure_date, "ts_code": "000001.SZ", "factor": "size", "value": -1.0},
            {"trade_date": return_date, "ts_code": "000001.SZ", "factor": "size", "value": -0.9},
        ]

    monkeypatch.setattr(risk_model_repository, "factor_exposures_between", fake_factor_exposures_between)
    monkeypatch.setattr(
        risk_model_repository,
        "load_exposure_panel_context_between",
        lambda **kwargs: [
            {"trade_date": exposure_date, "ts_code": "000001.SZ", "mcap": 100.0, "industry_code": "801010.SI"},
            {"trade_date": return_date, "ts_code": "000001.SZ", "mcap": 101.0, "industry_code": "801010.SI"},
        ],
    )
    monkeypatch.setattr(
        risk_model_repository,
        "load_fast_return_panels_between",
        lambda **kwargs: {return_date: {"as_of": return_date.isoformat(), "rows": [{"ts_code": "000001.SZ", "excess_ret": 0.01}]}},
    )
    monkeypatch.setattr(risk_model_repository, "factor_returns_history", lambda as_of, lookback_days: [{"trade_date": return_date, "factor": "style:size", "ret": 0.01}])
    monkeypatch.setattr(rms_compute, "_covariance_bias_test", lambda as_of: {"status": "ok"})

    def fail_per_day(*args, **kwargs):
        raise AssertionError("per-day reader should not be called")

    monkeypatch.setattr(rms_compute, "_next_trade_date", fail_per_day)
    monkeypatch.setattr(risk_model_repository, "factor_exposures_as_of", fail_per_day)
    monkeypatch.setattr(risk_model_repository, "load_exposure_panel_context", fail_per_day)
    monkeypatch.setattr(risk_model_repository, "load_fast_return_panel", fail_per_day)

    def fake_evaluate(rows, **kwargs):
        calls.append(("evaluate", kwargs["factor"], len(rows)))
        return {"samples": len(rows), "metrics": {"rank_ic": 0.0}}

    monkeypatch.setattr(rms_compute, "evaluate_factor_panel", fake_evaluate)

    result = risk_model_service.evaluate_risk_model_validation_window(start_date=exposure_date, end_date=return_date)

    assert result["evaluated_pairs"] == [{"exposure_date": exposure_date.isoformat(), "return_date": return_date.isoformat()}]
    assert result["factor_metrics"]["size"] == {"status": "ok", "samples": 1, "metrics": {"rank_ic": 0.0}}
    assert captured["factor_exposures_between"]["factors"] == risk_model_service.STYLE_FACTORS
    assert calls == [("evaluate", "risk_model:size", 1)]


def test_fd3_validation_uses_cap_weighted_exposure_correlation_for_orthogonality(monkeypatch: pytest.MonkeyPatch) -> None:
    exposure_date = date(2026, 6, 15)
    return_date = date(2026, 6, 16)
    codes = ("000001.SZ", "000002.SZ", "000003.SZ")
    weights = {"000001.SZ": 1.0, "000002.SZ": 5.0, "000003.SZ": 10.0}
    # beta is cap-weight orthogonal to size but equal-weight correlated.
    size_values = {"000001.SZ": -2.0, "000002.SZ": 0.0, "000003.SZ": -1.0}
    beta_values = {"000001.SZ": -2.0, "000002.SZ": 0.0, "000003.SZ": 1.0}
    exposure_rows = []
    context_rows = []
    for trade_date in (exposure_date, return_date):
        for code in codes:
            exposure_rows.append({"trade_date": trade_date, "ts_code": code, "factor": "size", "value": size_values[code]})
            exposure_rows.append({"trade_date": trade_date, "ts_code": code, "factor": "beta", "value": beta_values[code]})
            context_rows.append({"trade_date": trade_date, "ts_code": code, "mcap": weights[code], "industry_code": "801010.SI"})

    # F5 修②(2026-07-10):日期改由已加载 exposure 行派生——旧全窗扫读点被调即红
    def _fail_exposure_dates(**kwargs):
        raise AssertionError("factor_exposure_dates should not be called (F5 修②·dates derived from rows)")

    monkeypatch.setattr(risk_model_repository, "factor_exposure_dates", _fail_exposure_dates)
    monkeypatch.setattr(risk_model_repository, "factor_exposures_between", lambda **kwargs: exposure_rows)
    monkeypatch.setattr(risk_model_repository, "load_exposure_panel_context_between", lambda **kwargs: context_rows)
    monkeypatch.setattr(
        risk_model_repository,
        "load_fast_return_panels_between",
        lambda **kwargs: {
            return_date: {
                "as_of": return_date.isoformat(),
                "rows": [{"ts_code": code, "excess_ret": 0.01} for code in codes],
            }
        },
    )
    monkeypatch.setattr(
        risk_model_repository,
        "factor_returns_history",
        lambda as_of, lookback_days: [
            {"trade_date": exposure_date, "factor": "style:size", "ret": 0.01},
            {"trade_date": exposure_date, "factor": "style:beta", "ret": 0.02},
            {"trade_date": return_date, "factor": "style:size", "ret": 0.02},
            {"trade_date": return_date, "factor": "style:beta", "ret": 0.03},
        ],
    )
    monkeypatch.setattr(rms_compute, "_covariance_bias_test", lambda as_of: {"status": "ok"})
    monkeypatch.setattr(
        rms_compute,
        "evaluate_factor_panel",
        lambda rows, **kwargs: {"samples": len(rows), "metrics": {"rank_ic": 0.0}},
    )

    result = risk_model_service.evaluate_risk_model_validation_window(start_date=exposure_date, end_date=return_date)

    health = result["style_exposure_correlation_health"]
    assert health["primary_metric"] == "cap_weighted_exposure_correlation"
    assert health["threshold_abs"] == pytest.approx(0.10)
    assert health["status"] == "ok"
    assert result["style_correlation_metadata"]["equal_weighted"] == "diagnostic-only"
    assert result["style_correlation_matrix"]["beta"]["size"] == pytest.approx(0.0, abs=1e-12)
    assert abs(result["diagnostic_equal_weighted_style_correlation_matrix"]["beta"]["size"]) > 0.5
    assert health["cap_weighted"]["suspect_pairs"] == []


def test_h1_validation_segments_split_long_window(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[tuple[date, date]] = []

    def fake_window(*, start_date, end_date):
        calls.append((start_date, end_date))
        return {"start_date": start_date.isoformat(), "end_date": end_date.isoformat()}

    monkeypatch.setattr(rms_compute, "evaluate_risk_model_validation_window", fake_window)

    result = risk_model_service.evaluate_risk_model_validation_segments(
        start_date=date(2026, 1, 1),
        end_date=date(2026, 1, 10),
        segment_days=4,
    )

    assert calls == [
        (date(2026, 1, 1), date(2026, 1, 4)),
        (date(2026, 1, 5), date(2026, 1, 8)),
        (date(2026, 1, 9), date(2026, 1, 10)),
    ]
    assert len(result["segments"]) == 3


def test_rp5_bulk_context_matches_persisted_specific_and_factor_paths(monkeypatch: pytest.MonkeyPatch) -> None:
    exposure_date = date(2026, 6, 15)
    return_date = date(2026, 6, 16)
    next_date = date(2026, 6, 17)
    codes = [f"00000{idx + 1}.SZ" for idx in range(4)]
    exposure_rows = []
    context_rows = []
    for idx, code in enumerate(codes):
        exposure_rows.append({"trade_date": exposure_date, "ts_code": code, "factor": "size", "value": -1.0 + idx * 0.7})
        exposure_rows.append({"trade_date": return_date, "ts_code": code, "factor": "size", "value": -0.9 + idx * 0.7})
        context_rows.append({"trade_date": exposure_date, "ts_code": code, "mcap": 100.0 + idx * 10.0, "industry_code": "801010.SI"})
        context_rows.append({"trade_date": return_date, "ts_code": code, "mcap": 110.0 + idx * 10.0, "industry_code": "801010.SI"})
    factor_rows = [
        {"trade_date": return_date, "factor": "country", "ret": 0.001},
        {"trade_date": return_date, "factor": "industry:801010.SI", "ret": -0.002},
        {"trade_date": return_date, "factor": "style:size", "ret": 0.03},
    ]
    return_panel = {
        "as_of": return_date.isoformat(),
        "rows": [{"ts_code": code, "excess_ret": -0.04 + idx * 0.025} for idx, code in enumerate(codes)],
    }
    next_return_panel = {
        "as_of": next_date.isoformat(),
        "rows": [{"ts_code": code, "excess_ret": -0.03 + idx * 0.02} for idx, code in enumerate(codes)],
    }
    context = risk_model_service._BulkRiskBatchContext(
        start_date=next_date,
        end_date=next_date,
        factor_rows=factor_rows,
        exposure_rows=exposure_rows,
        exposure_context_rows=context_rows,
        return_panels={return_date: return_panel, next_date: next_return_panel},
        trade_dates=[exposure_date, return_date, next_date],
    )

    monkeypatch.setattr(risk_model_repository, "previous_trade_date", lambda as_of: exposure_date if as_of == return_date else return_date)
    monkeypatch.setattr(
        risk_model_repository,
        "factor_exposures_as_of",
        lambda as_of, exact=True: [row for row in exposure_rows if row["trade_date"] == as_of],
    )
    monkeypatch.setattr(
        risk_model_repository,
        "load_exposure_panel_context",
        lambda as_of, ts_codes=None: {
            row["ts_code"]: {"mcap": row["mcap"], "industry_code": row["industry_code"]}
            for row in context_rows
            if row["trade_date"] == as_of
        },
    )
    monkeypatch.setattr(
        risk_model_repository,
        "factor_returns_as_of",
        lambda as_of, exact=True: [row for row in factor_rows if row["trade_date"] == as_of],
    )
    monkeypatch.setattr(risk_model_repository, "load_fast_return_panel", lambda as_of: return_panel if as_of == return_date else next_return_panel)

    old_specific = {row["ts_code"]: row["specific_return"] for row in risk_model_service._specific_returns_from_persisted(return_date)}
    new_specific = {row["ts_code"]: row["specific_return"] for row in context.specific_returns_result(return_date)}
    assert new_specific == pytest.approx(old_specific, abs=1e-12)
    assert {row["ts_code"]: row["specific_return"] for row in context.specific_history(next_date)} == pytest.approx(old_specific, abs=1e-12)

    exposure_panel = risk_model_service._persisted_exposure_panel(return_date)
    old_factor = cross_section_factor_returns(align_lagged_exposure_returns([exposure_panel], [next_return_panel]))
    new_factor = context.factor_returns_result(next_date)
    assert new_factor["factor_returns"]["all"] == pytest.approx(old_factor["factor_returns"]["all"], abs=1e-12)

    old_cov_rows = []
    new_cov_rows = []
    for offset in range(20):
        trade_date = (return_date + timedelta(days=offset)).isoformat()
        scale = 1.0 + offset * 0.01
        source_old = old_factor["factor_returns"]["all"] if offset else {row["factor"]: row["ret"] for row in factor_rows}
        source_new = new_factor["factor_returns"]["all"] if offset else {row["factor"]: row["ret"] for row in factor_rows}
        old_cov_rows.extend({"trade_date": trade_date, "factor": factor, "ret": ret * scale} for factor, ret in source_old.items())
        new_cov_rows.extend({"trade_date": trade_date, "factor": factor, "ret": ret * scale} for factor, ret in source_new.items())
    old_cov = factor_covariance(old_cov_rows)
    new_cov = factor_covariance(new_cov_rows)
    assert old_cov["covariance_rows"] == new_cov["covariance_rows"]
    assert specific_risk(risk_model_service._specific_returns_from_persisted(return_date))["rows"] == specific_risk(context.specific_history(next_date))["rows"]


def test_rp4_bulk_direct_full_chain_matches_history_path(monkeypatch: pytest.MonkeyPatch) -> None:
    exposure_date = date(2026, 6, 15)
    return_date = date(2026, 6, 16)
    quote_rows = []
    history_start = exposure_date - timedelta(days=59)
    for idx in range(8):
        code = f"00000{idx + 1}.SZ"
        for offset in range(60):
            trade_date = history_start + timedelta(days=offset)
            price = 10.0 + idx * 0.8 + offset * (0.04 + idx * 0.003)
            quote_rows.append(
                {
                    "ts_code": code,
                    "name": "测试",
                    "status": "L",
                    "list_date": date(1991, 4, 3),
                    "trade_date": trade_date,
                    "close": price,
                    "pre_close": price - 0.03,
                    "pct_chg": 0.1,
                    "amount": 100.0 + offset,
                    "adj_factor": 1.0,
                    "total_mv": 100.0 + idx * 50.0,
                    "circ_mv": 80.0 + idx * 40.0,
                    "pb": 1.0 + idx * 0.1,
                    "pe_ttm": 8.0 + idx,
                    "turnover_rate": 0.2 + idx * 0.02 + offset * 0.001,
                }
            )
    store = risk_model_repository.BulkEstimationPanelStore(
        start_date=exposure_date,
        end_date=exposure_date,
        lookback_days=90,
        quote_rows=quote_rows,
    )
    industries = {f"00000{idx + 1}.SZ": {"industry_code": "801780.SI", "industry_name": "银行"} for idx in range(8)}
    monkeypatch.setattr(risk_model_repository, "industries_as_of", lambda ts_codes, as_of, level=1: industries)
    monkeypatch.setattr(risk_model_repository, "benchmark_memberships_as_of", lambda as_of, index_codes: {})

    history_exposure = risk_model_service.build_style_exposures(
        risk_model_service.assemble_bulk_estimation_panel(store, exposure_date, include_return_histories=True)
    )
    direct_exposure = risk_model_service.assemble_bulk_style_exposures(store, exposure_date)
    return_panel = {
        "as_of": return_date.isoformat(),
        "rows": [
            {"ts_code": f"00000{idx + 1}.SZ", "excess_ret": -0.02 + idx * 0.006}
            for idx in range(8)
        ],
    }

    history_returns = cross_section_factor_returns(align_lagged_exposure_returns([history_exposure], [return_panel]))
    direct_returns = cross_section_factor_returns(align_lagged_exposure_returns([direct_exposure], [return_panel]))

    assert history_returns["factor_returns"]["all"] == pytest.approx(direct_returns["factor_returns"]["all"], abs=1e-12)
    history_specific = {row["ts_code"]: row["specific_return"] for row in history_returns["specific_returns"]}
    direct_specific = {row["ts_code"]: row["specific_return"] for row in direct_returns["specific_returns"]}
    assert history_specific == pytest.approx(direct_specific, abs=1e-12)

    history_factor_rows = []
    direct_factor_rows = []
    for day_offset in range(20):
        scale = 1.0 + day_offset * 0.01
        trade_date = (return_date + timedelta(days=day_offset)).isoformat()
        history_factor_rows.extend(
            {"trade_date": trade_date, "factor": factor, "ret": value * scale + (idx + 1) * day_offset * 0.00001}
            for idx, (factor, value) in enumerate(history_returns["factor_returns"]["all"].items())
        )
        direct_factor_rows.extend(
            {"trade_date": trade_date, "factor": factor, "ret": value * scale + (idx + 1) * day_offset * 0.00001}
            for idx, (factor, value) in enumerate(direct_returns["factor_returns"]["all"].items())
        )
    assert factor_covariance(history_factor_rows)["covariance_rows"] == factor_covariance(direct_factor_rows)["covariance_rows"]
    assert specific_risk(history_returns["specific_returns"])["rows"] == specific_risk(direct_returns["specific_returns"])["rows"]
