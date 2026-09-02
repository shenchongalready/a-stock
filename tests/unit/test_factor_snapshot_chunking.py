from __future__ import annotations

from datetime import date
from typing import Any

import pytest

from src.services.data_sync import data_backfill_execution_service as service
from src.services.data_sync import task_run_service


pytestmark = pytest.mark.unit


def _codes(count: int) -> list[str]:
    return [f"{index:06d}.SZ" for index in range(1, count + 1)]


def _install_runtime(
    monkeypatch: pytest.MonkeyPatch,
    *,
    codes: list[str],
) -> dict[str, list[Any]]:
    import src.services.event.event_factor_service as event_factor_service
    import src.services.factor.factor_parts.context_batch as context_batch
    import src.services.market.market_regime_service as market_regime_service

    captured: dict[str, list[Any]] = {"contexts": [], "documents": [], "persists": [], "checkpoints": []}
    monkeypatch.setattr(service, "list_backfill_universe", lambda **_kwargs: list(reversed(codes)))
    monkeypatch.setattr(service.config_service, "get_system_tushare_parallel_workers", lambda *_args, **_kwargs: 1)
    monkeypatch.setattr(event_factor_service, "event_factor_global_context", lambda **_kwargs: {"global": {}})
    monkeypatch.setattr(market_regime_service, "compute_market_regime", lambda: {"market_phase": "neutral"})

    def contexts(chunk_codes: list[str]) -> dict[str, dict[str, str]]:
        captured["contexts"].append(list(chunk_codes))
        return {code: {"code": code} for code in chunk_codes}

    monkeypatch.setattr(context_batch, "load_stock_contexts_batch", contexts)
    monkeypatch.setattr(
        service,
        "compute_factor_snapshot",
        lambda code, **_kwargs: {
            "ts_code": code,
            "factor_date": "2026-08-28",
            "composite_score": 50.0,
            "summary": {"missing": []},
        },
    )
    monkeypatch.setattr(service, "build_factor_snapshot_rows", lambda snapshot: [{"ts_code": snapshot["ts_code"]}])

    def persist(rows: list[dict[str, Any]], *, ingest_batch_id: str) -> int:
        captured["persists"].append((ingest_batch_id, [row["ts_code"] for row in rows]))
        return len(rows)

    monkeypatch.setattr(service, "persist_factor_snapshot_rows", persist)
    monkeypatch.setattr(
        service,
        "upsert_factor_snapshot_document",
        lambda **kwargs: captured["documents"].append((kwargs["ts_code"], kwargs["factor_date"])),
    )

    def run_parallel(items: list[str], *, run_one, **_kwargs):
        return [run_one(item) for item in items]

    monkeypatch.setattr(service, "_run_parallel", run_parallel)
    monkeypatch.setattr(service, "_factor_snapshot_rss_sample", lambda: (16 * 1024 * 1024, 16 * 1024 * 1024))
    return captured


def test_chunks_are_sorted_and_idempotent_on_rerun(monkeypatch: pytest.MonkeyPatch) -> None:
    codes = _codes(55)
    captured = _install_runtime(monkeypatch, codes=codes)

    first = service.recompute_factor_snapshots_for_universe(
        end_date=date(2026, 8, 28),
        chunk_size=25,
    )
    first_contexts = list(captured["contexts"])
    first_documents = list(captured["documents"])
    first_persists = list(captured["persists"])
    second = service.recompute_factor_snapshots_for_universe(
        end_date=date(2026, 8, 28),
        chunk_size=25,
    )

    assert [len(chunk) for chunk in first_contexts] == [25, 25, 5]
    assert [code for chunk in first_contexts for code in chunk] == codes
    assert captured["contexts"][3:] == first_contexts
    assert captured["documents"][55:] == first_documents
    assert captured["persists"][3:] == first_persists
    assert len(set(first_documents)) == 55
    assert first["processed_count"] == second["processed_count"] == 55
    assert first["failed_count"] == second["failed_count"] == 0
    assert first["required_artifacts"]["snapshot_documents"]["present"] is True


def test_valid_checkpoint_resumes_after_last_committed_code(monkeypatch: pytest.MonkeyPatch) -> None:
    codes = _codes(60)
    captured = _install_runtime(monkeypatch, codes=codes)
    end = date(2026, 8, 28)
    fingerprint = service._factor_snapshot_workload_fingerprint(
        codes=codes,
        start_date=None,
        end_date=end,
        include_external=False,
    )
    saved = service._factor_snapshot_checkpoint_payload(
        workload_fingerprint=fingerprint,
        codes=codes,
        completed_count=25,
        next_chunk_size=25,
        chunk_count=1,
        total_timescale_synced=25,
        documents_written=25,
        peak_rss_bytes=32 * 1024 * 1024,
    )
    monkeypatch.setattr(service, "get_task_run", lambda _task_id: {"result": {"factor_snapshot_checkpoint": saved}})

    def persist_checkpoint(task_id: int, *, checkpoint: dict[str, Any]):
        captured["checkpoints"].append((task_id, checkpoint))
        return {"id": task_id}

    monkeypatch.setattr(service, "update_factor_snapshot_checkpoint", persist_checkpoint)

    result = service.recompute_factor_snapshots_for_universe(
        end_date=end,
        task_run_id=77,
        chunk_size=25,
    )

    assert [len(chunk) for chunk in captured["contexts"]] == [25, 10]
    assert captured["contexts"][0][0] == codes[25]
    assert result["processed_count"] == 60
    assert result["total_timescale_synced"] == 60
    assert result["documents_written"] == 60
    assert result["checkpoint"]["last_code"] == codes[-1]
    assert captured["checkpoints"][-1][1]["completed_count"] == 60


def test_checkpoint_fingerprint_mismatch_restarts_from_first_code(monkeypatch: pytest.MonkeyPatch) -> None:
    codes = _codes(30)
    captured = _install_runtime(monkeypatch, codes=codes)
    monkeypatch.setattr(
        service,
        "get_task_run",
        lambda _task_id: {
            "result": {
                "factor_snapshot_checkpoint": {
                    "workload_fingerprint": "wrong",
                    "planned_count": 30,
                    "completed_count": 25,
                    "last_code": codes[24],
                }
            }
        },
    )
    monkeypatch.setattr(service, "update_factor_snapshot_checkpoint", lambda *_args, **_kwargs: {"id": 78})

    result = service.recompute_factor_snapshots_for_universe(
        end_date=date(2026, 8, 28),
        task_run_id=78,
        chunk_size=25,
    )

    assert captured["contexts"][0][0] == codes[0]
    assert result["processed_count"] == 30


def test_soft_rss_limit_reduces_next_chunk(monkeypatch: pytest.MonkeyPatch) -> None:
    codes = _codes(200)
    captured = _install_runtime(monkeypatch, codes=codes)
    mb = 1024 * 1024
    samples = iter(
        [
            (100 * mb, 100 * mb),
            (300 * mb, 300 * mb),
            (150 * mb, 150 * mb),
            (150 * mb, 150 * mb),
            (150 * mb, 150 * mb),
            (150 * mb, 150 * mb),
        ]
    )
    monkeypatch.setattr(service, "_factor_snapshot_rss_sample", lambda: next(samples))

    result = service.recompute_factor_snapshots_for_universe(
        end_date=date(2026, 8, 28),
        chunk_size=100,
        rss_soft_limit_mb=256,
        rss_hard_limit_mb=512,
    )

    assert [len(chunk) for chunk in captured["contexts"]] == [100, 50, 50]
    assert result["final_chunk_size"] == 50
    assert result["peak_rss_bytes"] == 300 * mb


def test_hard_rss_limit_stops_before_computing(monkeypatch: pytest.MonkeyPatch) -> None:
    codes = _codes(30)
    captured = _install_runtime(monkeypatch, codes=codes)
    mb = 1024 * 1024
    monkeypatch.setattr(service, "_factor_snapshot_rss_sample", lambda: (600 * mb, 600 * mb))

    with pytest.raises(service.FactorSnapshotMemoryLimitError) as exc_info:
        service.recompute_factor_snapshots_for_universe(
            end_date=date(2026, 8, 28),
            chunk_size=25,
            rss_soft_limit_mb=256,
            rss_hard_limit_mb=512,
        )

    assert captured["contexts"] == []
    terminal = exc_info.value.terminal_result["factor_snapshot_checkpoint"]
    assert terminal["completed_count"] == 0
    assert terminal["stop_reason"] == "rss_hard_limit"


def test_chunk_failure_preserves_last_committed_cursor(monkeypatch: pytest.MonkeyPatch) -> None:
    codes = _codes(55)
    captured = _install_runtime(monkeypatch, codes=codes)
    persist_calls = 0

    def persist(rows: list[dict[str, Any]], *, ingest_batch_id: str) -> int:
        nonlocal persist_calls
        persist_calls += 1
        if persist_calls == 2:
            raise RuntimeError("simulated persistence loss")
        captured["persists"].append((ingest_batch_id, [row["ts_code"] for row in rows]))
        return len(rows)

    monkeypatch.setattr(service, "persist_factor_snapshot_rows", persist)

    with pytest.raises(service.FactorSnapshotChunkError) as exc_info:
        service.recompute_factor_snapshots_for_universe(
            end_date=date(2026, 8, 28),
            chunk_size=25,
        )

    terminal = exc_info.value.terminal_result
    assert terminal["factor_snapshot_checkpoint"]["completed_count"] == 25
    assert terminal["factor_snapshot_checkpoint"]["last_code"] == codes[24]
    assert terminal["failed"][0]["reason"] == "long_row_persist_failed"


def test_checkpoint_write_is_execution_token_fenced(monkeypatch: pytest.MonkeyPatch) -> None:
    captured: dict[str, Any] = {}
    monkeypatch.setattr(task_run_service, "_execution_write_is_blocked", lambda: False)
    monkeypatch.setattr(task_run_service, "_resolved_execution_token", lambda _task_id, _token: "lease-token")

    def fetch(query: str, params: dict[str, Any]) -> dict[str, Any]:
        captured.update(query=query, params=params)
        return {"id": params["task_id"]}

    monkeypatch.setattr(task_run_service, "fetch_one_returning", fetch)

    row = task_run_service.update_factor_snapshot_checkpoint(
        91,
        checkpoint={"completed_count": 25, "last_code": "000025.SZ"},
    )

    assert row == {"id": 91}
    assert "status = 'running'" in captured["query"]
    assert "execution_token = :execution_token" in captured["query"]
    assert captured["params"]["execution_token"] == "lease-token"
    assert '"completed_count": 25' in captured["params"]["checkpoint"]
