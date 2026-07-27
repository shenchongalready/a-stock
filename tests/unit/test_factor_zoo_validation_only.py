from __future__ import annotations

from datetime import date
from types import SimpleNamespace
from typing import Any

import pandas as pd
import pytest

from src.domain.schemas import QuantFactorBenchRequest
from src.services.factor import factor_zoo_service


pytestmark = pytest.mark.unit


def _bench_payload(*, validation_only: bool | None = None) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "factor_ids": ["academic_carhart_mom"],
        "ts_codes": ["000001.SZ", "000002.SZ"],
        "start_date": "2026-01-01",
        "end_date": "2026-01-02",
        "horizon_days": 1,
        "window_days": 60,
        "quantiles": 2,
        "min_samples_per_date": 2,
        "max_symbols": 2,
    }
    if validation_only is not None:
        payload["validation_only"] = validation_only
    return payload


def _configure_bench(monkeypatch):
    definition = SimpleNamespace(
        id="academic_carhart_mom",
        zoo="academic",
        formula="momentum",
        guard_status="pass",
        license="Apache-2.0",
        citation="test",
        min_warmup_bars=2,
    )
    dates = [date(2026, 1, 1), date(2026, 1, 2)]
    codes = ["000001.SZ", "000002.SZ"]
    rows = [
        {"ts_code": code, "trade_date": trade_date, "close": 10.0 + index}
        for index, trade_date in enumerate(dates)
        for code in codes
    ]
    snapshot_calls: list[list[dict[str, Any]]] = []
    stats_calls: list[dict[str, Any]] = []

    class _Analytics:
        def upsert_factor_snapshots(self, snapshot_rows, *, ingest_batch_id=None):
            snapshot_calls.append(list(snapshot_rows))
            return len(snapshot_rows)

    class _Historical:
        def upsert_factor_validation_daily_stats(self, **kwargs):
            stats_calls.append(kwargs)
            return len(kwargs["rows"])

    monkeypatch.setattr(factor_zoo_service, "get_factor", lambda _factor_id: definition)
    monkeypatch.setattr(factor_zoo_service, "load_market_rows", lambda **_kwargs: rows)
    monkeypatch.setattr(
        factor_zoo_service,
        "evaluate_factor",
        lambda _definition, _panel: pd.DataFrame([[1.0, 2.0], [1.5, 2.5]], index=dates, columns=codes),
    )
    monkeypatch.setattr(
        factor_zoo_service,
        "_validation_stats",
        lambda **_kwargs: [{"trade_date": dates[0], "samples": 2, "rank_ic": 0.1, "spread": 0.02}],
    )
    monkeypatch.setattr(factor_zoo_service, "_ANALYTICS_STORE", _Analytics())
    monkeypatch.setattr(factor_zoo_service, "_HISTORICAL_STORE", _Historical())
    return snapshot_calls, stats_calls


def test_validation_only_skips_snapshot_build_and_write_but_persists_stats(monkeypatch):
    snapshot_calls, stats_calls = _configure_bench(monkeypatch)
    monkeypatch.setattr(
        factor_zoo_service,
        "panel_to_snapshot_rows",
        lambda *_args, **_kwargs: pytest.fail("validation-only must not build snapshot rows"),
    )

    result = factor_zoo_service.run_factor_bench(_bench_payload(validation_only=True))

    assert result["ok"] is True
    assert snapshot_calls == []
    assert len(stats_calls) == 1
    assert result["rows_written"] == 0
    assert result["stats_written"] == 1
    assert result["factors"][0]["snapshots_written"] == 0
    assert result["factors"][0]["validation_rows_written"] == 1


def test_default_bench_is_validation_only_and_never_builds_snapshots(monkeypatch):
    snapshot_calls, stats_calls = _configure_bench(monkeypatch)
    monkeypatch.setattr(
        factor_zoo_service,
        "panel_to_snapshot_rows",
        lambda *_args, **_kwargs: pytest.fail("default bench must not build snapshot rows"),
    )

    result = factor_zoo_service.run_factor_bench(_bench_payload())

    assert result["ok"] is True
    assert snapshot_calls == []
    assert len(stats_calls) == 1
    assert result["rows_written"] == 0


def test_snapshot_persistence_requires_explicit_opt_in(monkeypatch):
    snapshot_calls, stats_calls = _configure_bench(monkeypatch)

    result = factor_zoo_service.run_factor_bench(_bench_payload(validation_only=False))

    assert result["ok"] is True
    assert len(snapshot_calls) == 1
    assert snapshot_calls[0]
    assert len(stats_calls) == 1
    assert result["rows_written"] == len(snapshot_calls[0])
    assert result["factors"][0]["snapshots_written"] == len(snapshot_calls[0])


def test_batch_enqueue_preserves_validation_only_in_normalized_task_payload(monkeypatch):
    captured: dict[str, Any] = {}

    def fake_create_task_run(**kwargs):
        captured.update(kwargs)
        return {"id": 17, "status": "queued"}

    monkeypatch.setattr(factor_zoo_service, "create_task_run", fake_create_task_run)
    monkeypatch.setattr(factor_zoo_service, "get_task_run", lambda _task_id: None)
    monkeypatch.setattr(factor_zoo_service, "latest_bench_data_version", lambda: "2026-01-02")
    monkeypatch.setattr(
        factor_zoo_service,
        "acquire_factor_bench_flight",
        lambda *_args, **_kwargs: SimpleNamespace(
            acquired=True,
            task_payload=lambda: {},
            keys=(),
        ),
    )
    request = QuantFactorBenchRequest(factor_ids=["academic_carhart_mom"], validation_only=True)

    result = factor_zoo_service.enqueue_factor_bench(payload=request.model_dump(), dispatch=False)

    assert result["task"]["id"] == 17
    assert captured["payload"]["validation_only"] is True
    assert QuantFactorBenchRequest(factor_ids=["academic_carhart_mom"]).validation_only is True
    assert factor_zoo_service._bench_payload({"factor_ids": ["academic_carhart_mom"]})["validation_only"] is True
