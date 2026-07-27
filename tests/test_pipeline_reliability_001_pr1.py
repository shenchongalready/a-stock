from __future__ import annotations

import os
import subprocess
from pathlib import Path


def test_worker_script_uses_project_dramatiq_entrypoint() -> None:
    script = Path("scripts/run_dramatiq_worker.sh").read_text(encoding="utf-8")
    assert "ASTOCK_WORKER_HEARTBEAT" in script
    assert "-m dramatiq" in script
    assert "src.workers.tasks" in script


def _run_worker_script_with_probe(tmp_path: Path, *, pgoptions: str | None = None) -> str:
    probe = tmp_path / "python-probe"
    probe.write_text("#!/bin/sh\nprintf '%s' \"$PGOPTIONS\"\n", encoding="utf-8")
    probe.chmod(0o755)
    env = {**os.environ, "PYTHON": str(probe)}
    if pgoptions is None:
        env.pop("PGOPTIONS", None)
    else:
        env["PGOPTIONS"] = pgoptions
    result = subprocess.run(
        ["bash", "scripts/run_dramatiq_worker.sh"],
        check=True,
        capture_output=True,
        text=True,
        env=env,
    )
    return result.stdout


def test_worker_script_persists_safe_postgres_defaults(tmp_path: Path) -> None:
    assert _run_worker_script_with_probe(tmp_path) == (
        "-c work_mem=16MB -c max_parallel_workers_per_gather=0 -c jit=off "
        "-c application_name=worker-default"
    )


def test_worker_script_preserves_explicit_pgoptions_override(tmp_path: Path) -> None:
    assert _run_worker_script_with_probe(tmp_path, pgoptions="-c work_mem=8MB") == (
        "-c work_mem=8MB -c application_name=worker-default"
    )


def test_ops_dashboard_exposes_worker_section() -> None:
    source = Path("src/services/ops/ops_monitoring_service.py").read_text(encoding="utf-8")
    assert '"worker": _section' in source
    assert "worker_heartbeat_snapshot" in source
    assert "def _worker_section" in source


def test_worker_health_queue_depth_counts_stale(monkeypatch) -> None:
    from src.services.data_sync import worker_health_service

    def fake_fetch_all(sql: str, params=None):  # noqa: ANN001
        if "GROUP BY queue_name, status" in sql:
            return [
                {"queue_name": "default", "status": "queued", "count": 3},
                {"queue_name": "default", "status": "running", "count": 2},
            ]
        return [{"task_type": "market.incremental_sync", "status": "queued", "count": 3}]

    monkeypatch.setattr(worker_health_service, "fetch_all", fake_fetch_all)
    monkeypatch.setattr(worker_health_service, "fetch_val", lambda sql, params=None: 1)

    snapshot = worker_health_service.task_queue_depth_snapshot(hours=24)

    assert snapshot["queued_total"] == 3
    assert snapshot["running_total"] == 2
    assert snapshot["stale_queued_total"] == 1
