from __future__ import annotations

from datetime import date
from types import SimpleNamespace
from typing import Any

import pytest


pytestmark = pytest.mark.unit


def _request(**overrides: Any) -> dict[str, Any]:
    payload = {
        "factor_ids": ["academic_carhart_mom"],
        "ts_codes": ["000001.SZ", "000002.SZ"],
        "start_date": "2026-01-01",
        "end_date": "2026-01-31",
        "horizon_days": 20,
        "window_days": 365,
        "quantiles": 5,
        "min_samples_per_date": 20,
        "max_symbols": 500,
    }
    payload.update(overrides)
    return payload


def test_validation_history_endpoint_is_registered_as_read_only_get() -> None:
    from src.api.quant_routes import router

    routes = {getattr(route, "path", ""): getattr(route, "methods", set()) for route in router.routes}

    assert routes["/quant/factors/{factor_id}/validation"] == {"GET"}
    assert "POST" in routes["/quant/factors/bench"]


def test_validation_history_reads_persisted_stats_without_compute_or_write(monkeypatch) -> None:
    import src.services.factor.factor_validation_history_service as history

    captured: dict[str, Any] = {}

    def fake_fetch_all(sql: str, params: dict[str, Any]):
        captured.update(sql=sql, params=params)
        return [
            {
                "trade_date": date(2026, 1, 2),
                "samples": 100,
                "ic": 0.1,
                "rank_ic": 0.2,
                "spread": 0.03,
                "query_version": "alpha_zoo_v2_qfq",
                "data_latest_date": date(2026, 1, 31),
            }
        ]

    monkeypatch.setattr(history, "get_factor", lambda _factor_id: SimpleNamespace(id="academic_carhart_mom"))
    monkeypatch.setattr(history, "fetch_all", fake_fetch_all)

    result = history.read_factor_validation_history("academic_carhart_mom")

    assert result["available"] is True
    assert result["points"] == [{"date": "2026-01-02", "ic": 0.1}]
    assert result["stats"]["rank_ic_mean"] == 0.2
    assert result["query_version"] == "alpha_zoo_v2_qfq"
    assert result["data_latest_date"] == "2026-01-31"
    assert "SELECT MAX(data_latest_date)" in captured["sql"]
    assert "INSERT" not in captured["sql"]
    assert "UPDATE" not in captured["sql"]
    assert captured["params"] == {
        "factor": "academic_carhart_mom",
        "horizon_days": 20,
        "window_days": 365,
        "quantiles": 5,
        "min_samples_per_date": 20,
    }


def test_server_idempotency_returns_existing_task_for_same_input(monkeypatch) -> None:
    import src.services.factor.factor_zoo_service as service

    monkeypatch.setattr(service, "latest_bench_data_version", lambda: "2026-01-31")
    monkeypatch.setattr(service, "build_factor_bench_idempotency_key", lambda *_args, **_kwargs: "canonical-key")
    monkeypatch.setattr(
        service,
        "acquire_factor_bench_flight",
        lambda *_args, **_kwargs: SimpleNamespace(
            acquired=False,
            existing_owner="canonical-key",
        ),
    )
    monkeypatch.setattr(
        service,
        "get_task_run_by_idempotency_key",
        lambda key: {"id": 41, "status": "running", "idempotency_key": key},
    )
    monkeypatch.setattr(
        service,
        "create_task_run",
        lambda **_kwargs: pytest.fail("same canonical input must not create a second task"),
    )

    result = service.enqueue_factor_bench(payload=_request())

    assert result["task"]["id"] == 41
    assert result["dispatch"] is None


def test_same_factor_window_single_flight_rejects_overlapping_parameters(monkeypatch) -> None:
    import src.services.factor.factor_zoo_service as service

    monkeypatch.setattr(service, "latest_bench_data_version", lambda: "2026-01-31")
    monkeypatch.setattr(service, "build_factor_bench_idempotency_key", lambda *_args, **_kwargs: "new-key")
    monkeypatch.setattr(
        service,
        "acquire_factor_bench_flight",
        lambda *_args, **_kwargs: SimpleNamespace(
            acquired=False,
            existing_owner="other-parameter-key",
        ),
    )
    monkeypatch.setattr(
        service,
        "create_task_run",
        lambda **_kwargs: pytest.fail("single-flight must stop the second task before DB insert"),
    )

    with pytest.raises(service.FactorBenchInFlight, match="same factor/window"):
        service.enqueue_factor_bench(payload=_request(quantiles=10))


def test_db_unique_race_returns_canonical_task_when_redis_degrades(monkeypatch) -> None:
    import src.services.factor.factor_zoo_service as service

    flight = SimpleNamespace(acquired=True, task_payload=lambda: {}, keys=())
    monkeypatch.setattr(service, "latest_bench_data_version", lambda: "registry-unavailable")
    monkeypatch.setattr(service, "build_factor_bench_idempotency_key", lambda *_args, **_kwargs: "canonical-key")
    monkeypatch.setattr(service, "acquire_factor_bench_flight", lambda *_args, **_kwargs: flight)
    monkeypatch.setattr(service, "create_task_run", lambda **_kwargs: (_ for _ in ()).throw(RuntimeError("unique race")))
    monkeypatch.setattr(
        service,
        "get_task_run_by_idempotency_key",
        lambda _key: {"id": 42, "status": "running", "idempotency_key": "canonical-key"},
    )
    monkeypatch.setattr(
        service,
        "release_acquired_factor_bench_flight",
        lambda _flight: pytest.fail("running canonical task must retain its flight"),
    )

    result = service.enqueue_factor_bench(payload=_request())

    assert result == {
        "task": {"id": 42, "status": "running", "idempotency_key": "canonical-key"},
        "dispatch": None,
    }


def test_canonical_key_hashes_parameters_data_and_algorithm_versions() -> None:
    from src.services.factor.factor_bench_control import build_factor_bench_idempotency_key

    base = _request(validation_only=True)
    reordered = {**base, "factor_ids": list(reversed(base["factor_ids"])), "ts_codes": list(reversed(base["ts_codes"]))}
    kwargs = {
        "query_version": "alpha_zoo_v2_qfq",
        "data_version": "2026-01-31",
        "created_by_user_id": 7,
        "account_id": None,
    }

    key = build_factor_bench_idempotency_key(base, **kwargs)

    assert key == build_factor_bench_idempotency_key(reordered, **kwargs)
    assert key != build_factor_bench_idempotency_key({**base, "validation_only": False}, **kwargs)
    assert key != build_factor_bench_idempotency_key(base, **{**kwargs, "data_version": "2026-02-02"})


def test_worker_releases_single_flight_even_when_bench_fails(monkeypatch) -> None:
    import src.services.task_handler_parts.quant as handler

    released: list[dict[str, Any]] = []
    payload = {"_bench_flight": {"owner": "owner", "keys": ["key"]}}
    monkeypatch.setattr(handler, "run_factor_bench", lambda *_args, **_kwargs: (_ for _ in ()).throw(RuntimeError("boom")))
    monkeypatch.setattr(handler, "release_factor_bench_flight", lambda value: released.append(value))

    with pytest.raises(RuntimeError, match="boom"):
        handler._quant_factor_bench_task(9, payload)

    assert released == [payload]
