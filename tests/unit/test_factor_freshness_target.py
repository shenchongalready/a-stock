from __future__ import annotations

from datetime import date
from typing import Any

import pytest


pytestmark = pytest.mark.unit


def test_latest_ok_dataset_dates_reads_registry_per_dataset(monkeypatch) -> None:
    import src.services.data_sync.data_freshness as freshness

    captured: dict[str, Any] = {}

    def fake_rows(sql: str, params: dict[str, Any]) -> list[dict[str, Any]]:
        captured.update(sql=sql, params=params)
        return [
            {"dataset": "daily", "latest_date": date(2026, 7, 15)},
            {"dataset": "adj_factors", "latest_date": date(2026, 7, 16)},
        ]

    monkeypatch.setattr(freshness, "rows", fake_rows)

    result = freshness.latest_ok_dataset_dates(("daily", "daily_basic", "adj_factors"))

    assert result == {
        "daily": date(2026, 7, 15),
        "daily_basic": None,
        "adj_factors": date(2026, 7, 16),
    }
    assert "FROM data_sync_progress" in captured["sql"]
    assert "status = 'OK'" in captured["sql"]
    assert "MAX(trade_date)" in captured["sql"]
    assert captured["params"] == {"datasets": ["daily", "daily_basic", "adj_factors"]}


def test_latest_factor_data_date_uses_common_min_when_adj_is_ahead(monkeypatch) -> None:
    import src.services.factor.factor_snapshot_document_service as svc

    monkeypatch.setattr(
        svc,
        "latest_ok_dataset_dates",
        lambda _datasets: {
            "daily": date(2026, 7, 15),
            "daily_basic": date(2026, 7, 15),
            "adj_factors": date(2026, 7, 16),
        },
    )
    monkeypatch.setattr(
        svc,
        "latest_dataset_dates",
        lambda _datasets: pytest.fail("hypertable fallback must not run when registry has rows"),
    )

    assert svc.latest_factor_data_date() == date(2026, 7, 15)


def test_latest_factor_data_date_falls_back_only_when_registry_empty(monkeypatch) -> None:
    import src.services.factor.factor_snapshot_document_service as svc

    monkeypatch.setattr(
        svc,
        "latest_ok_dataset_dates",
        lambda _datasets: {"daily": None, "daily_basic": None, "adj_factors": None},
    )
    fallback_calls: list[tuple[str, ...]] = []

    def fake_fallback(datasets):
        fallback_calls.append(tuple(datasets))
        return {
            "daily": date(2026, 7, 15),
            "daily_basic": date(2026, 7, 14),
            "adj_factors": date(2026, 7, 16),
        }

    monkeypatch.setattr(svc, "latest_dataset_dates", fake_fallback)

    assert svc.latest_factor_data_date() == date(2026, 7, 14)
    assert fallback_calls == [svc.FACTOR_DATA_DATASETS]


def test_latest_factor_data_date_does_not_hide_partial_registry(monkeypatch) -> None:
    import src.services.factor.factor_snapshot_document_service as svc

    monkeypatch.setattr(
        svc,
        "latest_ok_dataset_dates",
        lambda _datasets: {
            "daily": date(2026, 7, 15),
            "daily_basic": None,
            "adj_factors": date(2026, 7, 16),
        },
    )
    monkeypatch.setattr(
        svc,
        "latest_dataset_dates",
        lambda _datasets: pytest.fail("partial registry must stay incomplete, not scan hypertables"),
    )

    assert svc.latest_factor_data_date() is None


def test_adj_t0_ahead_no_longer_marks_snapshot_stale_or_requeues(monkeypatch) -> None:
    import src.services.factor.factor_snapshot_document_service as svc

    monkeypatch.setattr(
        svc,
        "latest_ok_dataset_dates",
        lambda _datasets: {
            "daily": date(2026, 7, 15),
            "daily_basic": date(2026, 7, 15),
            "adj_factors": date(2026, 7, 16),
        },
    )
    monkeypatch.setattr(
        svc,
        "latest_dataset_dates",
        lambda _datasets: pytest.fail("registry-backed read must not scan hypertables"),
    )
    monkeypatch.setattr(
        svc,
        "read_latest_factor_snapshot_document",
        lambda _code: {
            "data_as_of": date(2026, 7, 15),
            "document": {
                "ts_code": "000001.SZ",
                "composite_score": 70.0,
                "generated_at": "2026-07-15T21:00:00",
            },
        },
    )
    enqueued: list[tuple[str, date | None]] = []
    monkeypatch.setattr(
        svc,
        "enqueue_factor_snapshot_refresh",
        lambda code, target: enqueued.append((code, target)),
    )

    result = svc.factor_snapshot_read("000001.SZ")

    assert result["freshness"] == "fresh"
    assert result["data_as_of"] == "2026-07-15"
    assert result["latest_data_date"] == "2026-07-15"
    assert enqueued == []
