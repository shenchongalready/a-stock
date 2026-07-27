from __future__ import annotations

from copy import deepcopy
from datetime import date, datetime, timezone
from typing import Any

import pytest

from src.services.data_sync import task_run_creation_service as task_creation
from src.services.factor import factor_catalog_service as catalog
from src.services.factor.factor_parts import validation as validation_part
from src.services.factor.factor_validation_identity import (
    CANONICAL_FACTOR_VALIDATION_QUERY_VERSION,
    canonical_factor_validation_cache_key,
)
from src.services.report import report_input_snapshot_service as report_inputs
from src.services.stock import research_conclusion_service as conclusions


pytestmark = pytest.mark.unit

_AS_OF = date(2026, 7, 20)


class _Factor:
    def __init__(self, factor_id: str) -> None:
        self.factor_id = factor_id

    def to_dict(self) -> dict[str, Any]:
        return {"id": self.factor_id, "zoo": "core", "nickname": self.factor_id}


class _MemoryValidationStore:
    def __init__(self) -> None:
        self.rows: dict[tuple[str, date], dict[str, Any]] = {}
        self.batch_reads = 0

    def write(self, factor: str, query_version: str, rank_ic: float) -> None:
        self.rows[(factor, _AS_OF)] = {
            "factor": factor,
            "window_days": 365,
            "trade_date": _AS_OF,
            "samples": 100,
            "ic": rank_ic,
            "rank_ic": rank_ic,
            "top_return": 0.02,
            "bottom_return": 0.01,
            "spread": 0.01,
            "query_version": query_version,
        }

    def list_factor_validation_daily_stats_batch(self, *, factors: list[str], **_kwargs: Any) -> list[dict[str, Any]]:
        self.batch_reads += 1
        wanted = set(factors)
        return [dict(row) for row in self.rows.values() if row["factor"] in wanted]

    def list_factor_validation_daily_stats(self, *, factor: str, **_kwargs: Any) -> list[dict[str, Any]]:
        return [
            {key: value for key, value in row.items() if key not in {"factor", "window_days"}}
            for row in self.rows.values()
            if row["factor"] == factor
        ]


def _public_factor_outputs(monkeypatch: pytest.MonkeyPatch, store: _MemoryValidationStore) -> tuple[dict, dict]:
    catalog_result = catalog.build_factor_catalog(
        store,
        query_version="alpha_zoo_v2_unitfix",
        factor_loader=lambda **_kwargs: [_Factor("pe_ttm")],
    )
    monkeypatch.setattr(conclusions, "_STORE", store)
    conclusion_result = conclusions.factor_research_conclusions(factors=["pe_ttm"])
    return catalog_result, conclusion_result


def test_validate_factor_writes_physical_canonical_identity(monkeypatch: pytest.MonkeyPatch) -> None:
    captured: dict[str, Any] = {}

    class _Store:
        def latest_synced_market_date(self) -> date:
            return _AS_OF

        def upsert_factor_validation_daily_stats(self, **kwargs: Any) -> int:
            captured.update(kwargs)
            return len(kwargs["rows"])

    monkeypatch.setattr(validation_part, "_TIMESCALE_STORE", _Store())
    monkeypatch.setattr(
        validation_part,
        "_validation_rows",
        lambda *_args, **_kwargs: [{"factor_value": 1.0, "fwd_return": 0.02}],
    )
    monkeypatch.setattr(validation_part, "_attach_risk_model_exposures", lambda rows: rows)
    monkeypatch.setattr(
        validation_part,
        "_summarize_validation_detail",
        lambda **_kwargs: ([{"trade_date": _AS_OF, "samples": 1, "rank_ic": 0.1}], {}, {}),
    )

    result = validation_part.validate_factor(factor="pe_ttm")

    assert captured["factor"] == canonical_factor_validation_cache_key("pe_ttm")
    assert captured["factor"] != "pe_ttm"
    assert captured["query_version"] == CANONICAL_FACTOR_VALIDATION_QUERY_VERSION
    assert result["query_version"] == CANONICAL_FACTOR_VALIDATION_QUERY_VERSION


def test_ambiguous_v1_is_unavailable_until_canonical_refresh(monkeypatch: pytest.MonkeyPatch) -> None:
    store = _MemoryValidationStore()
    store.write("pe_ttm", "v1", 0.99)

    old_catalog, old_conclusions = _public_factor_outputs(monkeypatch, store)
    assert old_catalog["rows"][0]["ic_available"] is False
    assert old_catalog["rows"][0]["query_version"] is None
    assert old_conclusions["items"][0]["data_status"] == "missing_cache"
    assert old_conclusions["items"][0]["query_version"] is None

    store.write(
        canonical_factor_validation_cache_key("pe_ttm"),
        CANONICAL_FACTOR_VALIDATION_QUERY_VERSION,
        0.05,
    )
    current_catalog, current_conclusions = _public_factor_outputs(monkeypatch, store)
    assert current_catalog["rows"][0]["ic_available"] is True
    assert current_catalog["rows"][0]["mean_rank_ic"] == 0.05
    assert current_catalog["rows"][0]["query_version"] == CANONICAL_FACTOR_VALIDATION_QUERY_VERSION
    assert current_conclusions["items"][0]["data_status"] == "ok"
    assert current_conclusions["items"][0]["query_version"] == CANONICAL_FACTOR_VALIDATION_QUERY_VERSION
    assert store.batch_reads == 2


def test_raw_and_canonical_write_order_cannot_change_public_conclusions(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    outputs: list[tuple[dict, dict]] = []
    for order in (("raw", "canonical"), ("canonical", "raw")):
        store = _MemoryValidationStore()
        for source in order:
            if source == "raw":
                store.write("pe_ttm", "alpha_zoo_v2_unitfix", -0.88)
            else:
                store.write(
                    canonical_factor_validation_cache_key("pe_ttm"),
                    CANONICAL_FACTOR_VALIDATION_QUERY_VERSION,
                    0.08,
                )
        outputs.append(_public_factor_outputs(monkeypatch, store))
        assert store.batch_reads == 1

    assert outputs[0] == outputs[1]
    catalog_row = outputs[0][0]["rows"][0]
    conclusion_row = outputs[0][1]["items"][0]
    assert catalog_row["mean_rank_ic"] == conclusion_row["mean_rank_ic"] == 0.08
    assert catalog_row["query_version"] == conclusion_row["query_version"]


def test_k28_target_evidence_changes_version_and_rejects_old_snapshot(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    old_gate = {
        "status": "fresh",
        "as_of": _AS_OF.isoformat(),
        "anchor": report_inputs._trusted_explicit_anchor(_AS_OF),
        "datasets": [{"dataset": "daily", "latest_trade_date": "2026-07-19"}],
    }
    new_gate = deepcopy(old_gate)
    new_gate["datasets"][0]["latest_trade_date"] = _AS_OF.isoformat()
    old_version = report_inputs._target_gate_version(old_gate)
    new_version = report_inputs._target_gate_version(new_gate)
    assert old_version != new_version
    assert report_inputs._redis_key(
        ts_code="000001.SZ",
        account_id=7,
        latest_trade_date=_AS_OF,
        include_research=True,
        include_live_flows=False,
        target_version=old_version,
    ) != report_inputs._redis_key(
        ts_code="000001.SZ",
        account_id=7,
        latest_trade_date=_AS_OF,
        include_research=True,
        include_live_flows=False,
        target_version=new_version,
    )

    monkeypatch.setattr(report_inputs, "_snapshot_table_exists", lambda: True)
    monkeypatch.setattr(
        report_inputs,
        "fetch_one",
        lambda *_args, **_kwargs: {
            "snapshot": {"target_gate": old_gate, "status": "fresh"},
            "input_summary": {},
            "generated_at": datetime(2026, 7, 20, tzinfo=timezone.utc),
        },
    )
    assert report_inputs._load_snapshot(
        ts_code="000001.SZ",
        account_id=7,
        latest_trade_date=_AS_OF,
        include_research=True,
        include_live_flows=False,
        target_version=new_version,
    ) is None


@pytest.mark.parametrize(
    "overrides",
    [
        {"status": "succeeded", "error_code": None},
        {"status": "cancelled", "error_code": None},
        {"status": "failed", "error_code": "BUSINESS_FAILED"},
        {
            "status": "failed",
            "error_code": "DISPATCH_FAILED",
            "run_generation": 1,
            "started_at": datetime(2026, 7, 20, tzinfo=timezone.utc),
        },
    ],
)
def test_k24_k29_terminal_or_executed_task_cannot_revive_same_idempotency_key(
    monkeypatch: pytest.MonkeyPatch,
    overrides: dict[str, Any],
) -> None:
    existing = {
        "id": 501,
        "task_type": "report.stock_analysis",
        "queue_name": "llm",
        "status": "failed",
        "idempotency_key": "same-key",
        "concurrency_key": "report.stock_analysis:7:600000.SH",
        "payload": {"ts_code": "600000.SH", "window_days": 30},
        "created_by_user_id": 7,
        "account_id": 9,
        "error_code": "DISPATCH_FAILED",
        "run_generation": 0,
        "started_at": None,
        "execution_token": None,
        "worker_id": None,
        "lease_expires_at": None,
    }
    existing.update(overrides)
    monkeypatch.setattr(task_creation, "get_task_run_by_idempotency_key", lambda _key: dict(existing))
    monkeypatch.setattr(
        task_creation,
        "fetch_one_returning",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(AssertionError("terminal task must not be rewritten")),
    )

    reused = task_creation.create_task_run(
        task_type="report.stock_analysis",
        payload={"ts_code": "600000.SH", "window_days": 30},
        idempotency_key="same-key",
        created_by_user_id=7,
        account_id=9,
    )

    assert reused["id"] == 501
    assert reused.created is False
    assert task_creation.task_run_should_dispatch(reused) is False
