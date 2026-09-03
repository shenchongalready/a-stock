from __future__ import annotations

from datetime import date

import pytest

from src.quant.risk_model.specific_risk import (
    specific_risk,
    specific_risk_from_raw_statistics,
    specific_risk_raw_statistics,
)
from src.repositories import risk_model_repository
from src.repositories.risk_model_repository_parts import estimation_panel
from src.services.factor import risk_model_service
from src.services.factor.risk_model_service_parts import compute as rms_compute
from src.services.factor.risk_model_service_parts import memory as rms_memory


TARGET = date(2026, 9, 2)


def _input_snapshot(*, basic_rows: int = 5_523, fingerprint: str = "input-v1") -> dict:
    return {
        "trade_date": TARGET.isoformat(),
        "fingerprint": fingerprint,
        "dependencies": {
            "ts_daily_quotes": {"row_count": 5_523},
            "ts_daily_basic": {"row_count": basic_rows},
            "ts_adj_factors": {"row_count": 5_546},
        },
    }


def _complete_output_counts(*, exposures: int = 5_300) -> dict[str, int]:
    return {
        "factor_exposures": exposures * 8,
        "exposure_universe": exposures,
        "factor_returns": 41,
        "factor_covariance": 1_764,
        "specific_returns": exposures,
        "specific_return_universe": exposures,
        "specific_risk": exposures,
        "specific_risk_universe": exposures,
    }


@pytest.fixture(autouse=True)
def _daily_contract_defaults(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        rms_compute.risk_model_repository,
        "risk_model_daily_input_snapshot",
        lambda _trade_date: _input_snapshot(),
    )
    monkeypatch.setattr(
        rms_compute.risk_model_repository,
        "risk_model_daily_output_counts",
        lambda _trade_date: _complete_output_counts(),
    )


def _memory_snapshot(*, stage: str, event: str, over: bool = False) -> dict[str, object]:
    return {
        "captured_at": "2026-09-02T12:00:00+00:00",
        "stage": stage,
        "event": event,
        "vm_rss_bytes": 700_000_000,
        "vm_hwm_bytes": 710_000_000,
        "cgroup_memory_current_bytes": 800_000_000,
        "cgroup_memory_max_bytes": 3 * 1024**3,
        "cgroup_memory_events": {"oom": 0, "oom_kill": 0},
        "configured_hard_limit_bytes": 3 * 1024**3,
        "effective_hard_limit_bytes": 3 * 1024**3,
        "soft_limit_bytes": 2_576_980_377,
        "memory_floor_bytes": 512 * 1024**2,
        "observed_bytes": 2_600_000_000 if over else 800_000_000,
        "over_soft_limit": over,
    }


def test_stage_memory_is_persisted_with_process_and_cgroup_evidence(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    writes: list[dict[str, object]] = []
    monkeypatch.setattr(
        rms_memory,
        "process_memory_snapshot",
        lambda *, stage, event: _memory_snapshot(stage=stage, event=event),
    )
    monkeypatch.setattr(
        rms_memory,
        "checkpoint_running_unit",
        lambda unit_id, **kwargs: writes.append(kwargs["metadata"]) or {"id": unit_id},
    )
    checkpoint = rms_memory.RiskModelUnitCheckpoint(
        {"id": 2617491, "task_run_id": 13557, "attempt_count": 2, "metadata": {}},
        TARGET,
        input_snapshot=_input_snapshot(),
    )

    checkpoint.stage_start("factor_covariance")
    checkpoint.stage_complete("factor_covariance", {"covariance_written": 1764})

    saved = writes[-1]["risk_model_checkpoint"]
    assert saved["completed_stages"] == ["factor_covariance"]
    assert saved["last_memory"]["vm_rss_bytes"] == 700_000_000
    assert saved["last_memory"]["vm_hwm_bytes"] == 710_000_000
    assert saved["last_memory"]["cgroup_memory_current_bytes"] == 800_000_000
    assert saved["last_memory"]["cgroup_memory_events"] == {"oom": 0, "oom_kill": 0}


def test_target_day_input_snapshot_changes_on_any_dependency_version(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    versions = {
        "ts_daily_quotes": [5_523, "quotes-v1", "quotes-hash"],
        "ts_daily_basic": [0, None, "empty-hash"],
        "ts_adj_factors": [5_546, "adj-v1", "adj-hash"],
    }

    def fake_fetch_all(sql, params):
        assert params == {"trade_date": TARGET}
        table_name = next(name for name in versions if f"FROM {name} " in str(sql))
        count, batch, content_hash = versions[table_name]
        return [
            {
                "row_count": count,
                "max_ingest_batch_id": batch,
                "content_hash": content_hash,
            }
        ]

    monkeypatch.setattr(estimation_panel, "fetch_all", fake_fetch_all)
    before = estimation_panel.risk_model_daily_input_snapshot(TARGET)
    versions["ts_daily_basic"] = [5_523, "basic-v2", "basic-hash"]
    after = estimation_panel.risk_model_daily_input_snapshot(TARGET)

    assert before["dependencies"]["ts_daily_basic"]["row_count"] == 0
    assert after["dependencies"]["ts_daily_basic"]["row_count"] == 5_523
    assert before["fingerprint"] != after["fingerprint"]


def test_soft_limit_abort_checkpoints_and_terminalizes_unit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    checkpoint_writes: list[dict[str, object]] = []
    failed: list[dict[str, object]] = []
    monkeypatch.setattr(
        rms_memory,
        "process_memory_snapshot",
        lambda *, stage, event: _memory_snapshot(stage=stage, event=event, over=True),
    )
    monkeypatch.setattr(
        rms_memory,
        "checkpoint_running_unit",
        lambda unit_id, **kwargs: checkpoint_writes.append(kwargs["metadata"]) or {"id": unit_id},
    )
    monkeypatch.setattr(
        rms_compute,
        "mark_unit_failed_fenced",
        lambda unit_id, **kwargs: failed.append({"unit_id": unit_id, **kwargs}) or {"id": unit_id},
    )
    monkeypatch.setattr(
        rms_compute,
        "mark_unit_ok_fenced",
        lambda *args, **kwargs: pytest.fail("soft-limit unit must not be marked OK"),
    )

    result = risk_model_service._process_daily_unit(
        {"id": 2617491, "task_run_id": 13557, "attempt_count": 2, "window_start": TARGET, "metadata": {}}
    )

    assert result["ok"] is False
    assert result["error_code"] == "RISK_MODEL_MEMORY_SOFT_LIMIT"
    assert checkpoint_writes[-1]["risk_model_checkpoint"]["last_memory"]["over_soft_limit"] is True
    assert failed[0]["error_code"] == "RISK_MODEL_MEMORY_SOFT_LIMIT"
    assert failed[0]["metadata"]["risk_model_checkpoint"]["status"] == "aborted"


def test_checkpoint_resume_skips_completed_stages_and_is_idempotent(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[str] = []
    saved = {
        "version": rms_memory.CHECKPOINT_VERSION,
        "workload_fingerprint": rms_memory.workload_fingerprint(TARGET),
        "trade_date": TARGET.isoformat(),
        "input_fingerprint": "input-v1",
        "input_snapshot": _input_snapshot(),
        "completed_stages": ["exposures", "factor_returns"],
        "snapshots": [],
        "artifacts": {
            "exposures": {"rows": 5, "rows_written": 7},
            "factor_returns": {"rows_written": 3, "specific_returns_written": 4},
        },
        "status": "aborted",
    }
    monkeypatch.setattr(
        rms_memory,
        "process_memory_snapshot",
        lambda *, stage, event: _memory_snapshot(stage=stage, event=event),
    )
    monkeypatch.setattr(rms_memory, "checkpoint_running_unit", lambda unit_id, **kwargs: {"id": unit_id})
    monkeypatch.setattr(
        rms_compute,
        "_cached_bulk_exposure_results",
        lambda *_args, **_kwargs: pytest.fail("completed exposure stage must be skipped"),
    )
    monkeypatch.setattr(
        rms_compute,
        "persist_factor_returns",
        lambda *_args, **_kwargs: pytest.fail("completed factor-return stage must be skipped"),
    )
    monkeypatch.setattr(
        rms_compute,
        "persist_factor_covariance_forecast",
        lambda *_args, **_kwargs: calls.append("factor_covariance") or {"covariance_written": 2},
    )
    monkeypatch.setattr(
        rms_compute,
        "persist_specific_risk_chunked",
        lambda *_args, **_kwargs: calls.append("specific_risk") or {"specific_written": 6, "chunks": 2},
    )
    terminal: list[dict[str, object]] = []
    monkeypatch.setattr(
        rms_compute,
        "mark_unit_ok_fenced",
        lambda unit_id, **kwargs: terminal.append(kwargs) or {"id": unit_id},
    )

    result = risk_model_service._process_daily_unit(
        {
            "id": 2617491,
            "task_run_id": 13557,
            "attempt_count": 3,
            "window_start": TARGET,
            "metadata": {"risk_model_checkpoint": saved},
        }
    )

    assert calls == ["factor_covariance", "specific_risk"]
    assert result["ok"] is True
    assert result["rows_written"] == 22
    assert result["checkpoint"]["completed_stages"] == list(rms_memory.DAILY_STAGES)
    assert terminal[0]["metadata"]["risk_model_checkpoint"]["status"] == "completed"


def test_input_fingerprint_change_invalidates_checkpoint_and_recomputes_from_exposures(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[str] = []
    saved = {
        "version": rms_memory.CHECKPOINT_VERSION,
        "workload_fingerprint": rms_memory.workload_fingerprint(TARGET),
        "trade_date": TARGET.isoformat(),
        "input_fingerprint": "before-basic-backfill",
        "input_snapshot": _input_snapshot(basic_rows=0, fingerprint="before-basic-backfill"),
        "completed_stages": list(rms_memory.DAILY_STAGES),
        "snapshots": [],
        "artifacts": {},
        "status": "completed",
    }
    monkeypatch.setattr(
        rms_compute,
        "_cached_bulk_exposure_results",
        lambda *_args, **_kwargs: calls.append("exposures") or {TARGET: {"rows": 5_300}},
    )
    monkeypatch.setattr(
        rms_compute,
        "persist_factor_returns",
        lambda *_args, **_kwargs: calls.append("factor_returns") or {"rows_written": 41},
    )
    monkeypatch.setattr(
        rms_compute,
        "persist_factor_covariance_forecast",
        lambda *_args, **_kwargs: calls.append("factor_covariance") or {"covariance_written": 1_764},
    )
    monkeypatch.setattr(
        rms_compute,
        "persist_specific_risk_chunked",
        lambda *_args, **_kwargs: calls.append("specific_risk") or {"specific_written": 5_300},
    )
    monkeypatch.setattr(rms_memory, "checkpoint_running_unit", lambda *_args, **_kwargs: {})
    monkeypatch.setattr(
        rms_compute,
        "mark_unit_ok_fenced",
        lambda unit_id, **kwargs: {"id": unit_id},
    )

    result = risk_model_service._process_daily_unit(
        {
            "id": 2627501,
            "task_run_id": 13661,
            "attempt_count": 3,
            "window_start": TARGET,
            "metadata": {"risk_model_checkpoint": saved},
        }
    )

    assert result["ok"] is True
    assert calls == list(rms_memory.DAILY_STAGES)
    assert result["checkpoint"]["invalidation"]["reason"] == "input_changed"
    assert result["checkpoint"]["input_fingerprint"] == "input-v1"


@pytest.mark.parametrize(
    ("exposures", "expected_code"),
    [(0, "output_empty"), (100, "output_below_floor")],
)
def test_output_contract_failure_keeps_unit_non_ok(
    monkeypatch: pytest.MonkeyPatch,
    exposures: int,
    expected_code: str,
) -> None:
    failed: list[dict[str, object]] = []
    monkeypatch.setattr(
        rms_compute.risk_model_repository,
        "risk_model_daily_output_counts",
        lambda _trade_date: _complete_output_counts(exposures=exposures),
    )
    monkeypatch.setattr(
        rms_compute,
        "_cached_bulk_exposure_results",
        lambda *_args, **_kwargs: {TARGET: {"rows": exposures}},
    )
    monkeypatch.setattr(rms_compute, "persist_factor_returns", lambda *_args: {"rows_written": 41})
    monkeypatch.setattr(
        rms_compute,
        "persist_factor_covariance_forecast",
        lambda *_args: {"covariance_written": 1_764},
    )
    monkeypatch.setattr(
        rms_compute,
        "persist_specific_risk_chunked",
        lambda *_args, **_kwargs: {"specific_written": exposures},
    )
    monkeypatch.setattr(rms_memory, "checkpoint_running_unit", lambda *_args, **_kwargs: {})
    monkeypatch.setattr(
        rms_compute,
        "mark_unit_failed_fenced",
        lambda unit_id, **kwargs: failed.append({"unit_id": unit_id, **kwargs}) or {},
    )
    monkeypatch.setattr(
        rms_compute,
        "mark_unit_ok_fenced",
        lambda *_args, **_kwargs: pytest.fail("incomplete output must not be marked OK"),
    )

    result = risk_model_service._process_daily_unit(
        {
            "id": 2627501,
            "task_run_id": 13661,
            "attempt_count": 3,
            "window_start": TARGET,
            "metadata": {},
        }
    )

    assert result["ok"] is False
    assert result["error_code"] == expected_code
    assert failed[0]["error_code"] == expected_code


def test_expired_same_task_target_is_reclaimed_without_group_wide_update(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured: dict[str, object] = {}

    def fake_fetch_all(sql, params):
        captured["sql"] = str(sql)
        captured["params"] = params
        return [
            {
                "outcome": "reclaimed",
                "id": 2617491,
                "owner_task_run_id": 13557,
                "attempt_count": 1,
                "same_task": True,
                "lock_expired": True,
                "heartbeat_expired": True,
            }
        ]

    monkeypatch.setattr(estimation_panel, "fetch_all", fake_fetch_all)
    rows = risk_model_repository.reclaim_expired_risk_model_daily_orphans(
        group_key="risk-model:daily",
        target_dates=[TARGET],
        task_run_id=13557,
        stale_minutes=30,
    )

    assert [row["id"] for row in rows] == [2617491]
    assert "window_start = ANY(:target_dates)" in captured["sql"]
    assert "task_run_id = :task_run_id AS same_task" in captured["sql"]
    assert "'reason', 'orphan_after_signal'" in captured["sql"]
    assert "attempt_count = attempt_count + 1" not in captured["sql"]


@pytest.mark.parametrize(
    ("same_task", "lock_expired", "heartbeat_expired"),
    [(False, True, True), (True, False, True), (True, True, False)],
)
def test_other_task_or_live_target_raises_typed_orphan_failure(
    monkeypatch: pytest.MonkeyPatch,
    same_task: bool,
    lock_expired: bool,
    heartbeat_expired: bool,
) -> None:
    monkeypatch.setattr(
        estimation_panel,
        "fetch_all",
        lambda *_args, **_kwargs: [
            {
                "outcome": "blocked",
                "id": 2617491,
                "owner_task_run_id": 999 if not same_task else 13557,
                "attempt_count": 1,
                "same_task": same_task,
                "lock_expired": lock_expired,
                "heartbeat_expired": heartbeat_expired,
            }
        ],
    )

    with pytest.raises(estimation_panel.RiskModelOrphanUnitError):
        risk_model_repository.reclaim_expired_risk_model_daily_orphans(
            group_key="risk-model:daily",
            target_dates=[TARGET],
            task_run_id=13557,
            stale_minutes=30,
        )


def test_chunked_descriptor_loader_releases_history_arrays_between_chunks(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    rows = [{"ts_code": code, "trade_date": TARGET} for code in ("A", "B", "C")]
    chunks: list[tuple[str, ...]] = []
    progress: list[tuple[int, int]] = []
    monkeypatch.setattr(estimation_panel, "load_estimation_panel_rows", lambda *_args, **_kwargs: rows)

    def fake_histories(codes, *_args, **_kwargs):
        chunks.append(tuple(codes))
        return {code: {"excess_return_history": [0.01, 0.02]} for code in codes}

    monkeypatch.setattr(estimation_panel, "_load_return_histories", fake_histories)
    monkeypatch.setattr(estimation_panel, "_load_financial_histories", lambda codes, *_args: {code: {"revenue_growth": 0.1} for code in codes})
    monkeypatch.setattr(estimation_panel, "_rolling_descriptors_from_histories", lambda values: {"beta_252d_hl63": float(len(values["excess_return_history"]))})

    result = risk_model_repository.load_estimation_panel_rows_with_chunked_descriptors(
        TARGET,
        chunk_size=2,
        progress_callback=lambda done, total: progress.append((done, total)),
    )

    assert chunks == [("A", "B"), ("C",)]
    assert progress == [(2, 3), (3, 3)]
    assert all("excess_return_history" not in row for row in result)
    assert [row["beta_252d_hl63"] for row in result] == [2.0, 2.0, 2.0]


def test_chunked_specific_risk_matches_full_market_shrinkage() -> None:
    rows = [
        {
            "trade_date": date(2026, 7, day),
            "ts_code": code,
            "industry_code": industry,
            "specific_return": (index + 1) * day / 10_000,
        }
        for day in range(1, 26)
        for index, (code, industry) in enumerate(
            (("A", "I1"), ("B", "I1"), ("C", "I2"), ("D", "I2"))
        )
    ]
    full = specific_risk(rows, halflife=6, min_observations=5, shrinkage_weight=0.5)
    raw = specific_risk_raw_statistics(
        [row for row in rows if row["ts_code"] in {"A", "B"}],
        halflife=6,
        min_observations=5,
    )
    raw.extend(
        specific_risk_raw_statistics(
            [row for row in rows if row["ts_code"] in {"C", "D"}],
            halflife=6,
            min_observations=5,
        )
    )
    chunked = specific_risk_from_raw_statistics(
        raw,
        halflife=6,
        min_observations=5,
        shrinkage_weight=0.5,
    )

    assert chunked == full
