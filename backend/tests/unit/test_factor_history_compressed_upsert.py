from __future__ import annotations

from contextlib import contextmanager
from datetime import date
from typing import Any

import pytest

from src.services.factor import factor_history_service as service

pytestmark = pytest.mark.unit


class _ScalarResult:
    def __init__(self, value: Any) -> None:
        self.value = value

    def scalar_one_or_none(self) -> Any:
        return self.value


def _fixed_rss(monkeypatch: pytest.MonkeyPatch) -> None:
    snapshots = iter(
        [
            {"rss_bytes": 100, "rss_peak_bytes": 125},
            {"rss_bytes": 110, "rss_peak_bytes": 140},
        ]
    )
    monkeypatch.setattr(service, "_rss_snapshot", lambda: next(snapshots))


def test_compressed_window_sets_bounded_limit_and_writes_in_same_transaction(monkeypatch):
    monkeypatch.setattr(
        service,
        "_compressed_chunk_candidates",
        lambda **_kwargs: [{"chunk_schema": "_timescaledb_internal", "chunk_name": "c1", "candidate_rows": 167_272}],
    )
    monkeypatch.setattr(service, "fetch_val", lambda *_args, **_kwargs: pytest.fail("compressed path used fetch_val"))
    _fixed_rss(monkeypatch)
    statements: list[tuple[int, str, dict[str, Any]]] = []

    class _Session:
        def execute(self, statement, params):
            sql = str(statement)
            statements.append((id(self), sql, params))
            return _ScalarResult(17 if "INSERT INTO ts_factor_snapshots" in sql else None)

    session = _Session()

    @contextmanager
    def fake_session_scope():
        yield session

    monkeypatch.setattr(service, "session_scope", fake_session_scope)
    result = service._backfill_factor_history_window_observed(
        start_date=date(2026, 7, 27),
        end_date=date(2026, 7, 27),
        ts_codes=["000001.SZ"],
        ingest_batch_id="canary",
    )

    assert len(statements) == 2
    assert len({entry[0] for entry in statements}) == 1
    assert "set_config('timescaledb.max_tuples_decompressed_per_dml_transaction'" in statements[0][1]
    assert statements[0][2] == {"row_limit": "250000"}
    assert "INSERT INTO ts_factor_snapshots" in statements[1][1]
    assert result["rows_written"] == 17
    assert result["timescale_dml"] == {
        "compressed_chunk_count": 1,
        "decompression_candidate_rows": 167_272,
        "decompression_row_limit": 250_000,
        "limit_applied": True,
        "rows_written": 17,
        "elapsed_ms": result["timescale_dml"]["elapsed_ms"],
        "rss_before_bytes": 100,
        "rss_after_bytes": 110,
        "rss_peak_bytes": 140,
    }


def test_uncompressed_window_keeps_existing_fetch_val_path_without_relaxation(monkeypatch):
    monkeypatch.setattr(service, "_compressed_chunk_candidates", lambda **_kwargs: [])
    writes: list[tuple[str, dict[str, Any]]] = []
    monkeypatch.setattr(
        service,
        "fetch_val",
        lambda sql, params: writes.append((str(sql), params)) or 9,
    )
    monkeypatch.setattr(service, "session_scope", lambda: pytest.fail("uncompressed path opened custom session"))
    _fixed_rss(monkeypatch)

    result = service._backfill_factor_history_window_observed(
        start_date=date(2026, 8, 31),
        end_date=date(2026, 9, 1),
        ts_codes=["000001.SZ"],
        ingest_batch_id="normal",
    )

    assert len(writes) == 1
    assert "INSERT INTO ts_factor_snapshots" in writes[0][0]
    assert result["rows_written"] == 9
    assert result["timescale_dml"]["compressed_chunk_count"] == 0
    assert result["timescale_dml"]["decompression_candidate_rows"] == 0
    assert result["timescale_dml"]["decompression_row_limit"] is None
    assert result["timescale_dml"]["limit_applied"] is False


def test_compressed_candidate_over_limit_is_typed_and_never_starts_dml(monkeypatch):
    monkeypatch.setattr(
        service,
        "_compressed_chunk_candidates",
        lambda **_kwargs: [{"chunk_schema": "_timescaledb_internal", "chunk_name": "c1", "candidate_rows": 250_001}],
    )
    monkeypatch.setattr(service, "fetch_val", lambda *_args, **_kwargs: pytest.fail("over-limit path started DML"))
    monkeypatch.setattr(service, "session_scope", lambda: pytest.fail("over-limit path opened a write transaction"))

    with pytest.raises(service.decompress_over_limit) as caught:
        service._backfill_factor_history_window_observed(
            start_date=date(2026, 7, 27),
            end_date=date(2026, 7, 27),
            ts_codes=["000001.SZ"],
            ingest_batch_id="rejected",
        )

    assert type(caught.value).__name__ == "decompress_over_limit"
    assert caught.value.code == "decompress_over_limit"
    assert caught.value.terminal_result == {
        "error_code": "decompress_over_limit",
        "timescale_dml": {
            "compressed_chunk_count": 1,
            "decompression_candidate_rows": 250_001,
            "decompression_row_limit": 250_000,
            "dml_started": False,
        },
    }


def test_backfill_result_persists_window_timescale_metadata(monkeypatch):
    observed = {
        "compressed_chunk_count": 1,
        "decompression_candidate_rows": 167_272,
        "decompression_row_limit": 250_000,
        "limit_applied": True,
        "rows_written": 3,
        "elapsed_ms": 12.5,
        "rss_before_bytes": 100,
        "rss_after_bytes": 110,
        "rss_peak_bytes": 140,
    }
    monkeypatch.setattr(
        service,
        "_backfill_factor_history_window_observed",
        lambda **_kwargs: {"rows_written": 3, "timescale_dml": observed},
    )

    result = service.backfill_factor_history_asof(
        start_date=date(2026, 7, 27),
        end_date=date(2026, 7, 27),
        ts_codes=["000001.SZ"],
        chunk_days=1,
    )

    assert result["total_rows_written"] == 3
    assert result["sample"][0]["timescale_dml"] == observed
