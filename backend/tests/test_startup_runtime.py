from __future__ import annotations

import threading
import time
from pathlib import Path

from src.infrastructure.startup_observability import startup_runtime_status


def test_startup_background_task_does_not_block_and_records_status() -> None:
    from src import main

    started = threading.Event()
    release = threading.Event()

    def target() -> dict[str, object]:
        started.set()
        release.wait(timeout=2)
        return {"ok": True, "rows": 3}

    before = time.perf_counter()
    thread = main._start_background_startup_task("test_nonblocking_startup_step", target)
    elapsed = time.perf_counter() - before

    assert elapsed < 0.5
    assert started.wait(timeout=1)
    status = startup_runtime_status()
    step = next(item for item in status["steps"] if item["name"] == "test_nonblocking_startup_step")
    assert step["status"] in {"queued", "running"}

    release.set()
    thread.join(timeout=2)
    status = startup_runtime_status()
    step = next(item for item in status["steps"] if item["name"] == "test_nonblocking_startup_step")
    assert step["status"] == "completed"
    assert step["duration_ms"] >= 0
    assert step["result"] == {"ok": True, "rows": 3}


def test_lifespan_schedules_slow_startup_work_in_background() -> None:
    source = Path("src/main.py").read_text(encoding="utf-8")
    lifespan_block = source[source.index("async def lifespan") : source.index("OPENAPI_TAGS")]

    assert '_start_background_startup_task("reconcile_stale_runs"' in lifespan_block
    assert '_start_background_startup_task("stock_metadata_startup_check"' in lifespan_block
    assert "reconcile_stale_runs()" not in lifespan_block
    assert "sync_stock_basic(list_status=\"L\")" not in lifespan_block


def test_ops_dashboard_exposes_startup_runtime_status() -> None:
    source = Path("src/services/ops/ops_monitoring_service.py").read_text(encoding="utf-8")

    assert "startup_runtime_status" in source
    assert '"startup_runtime": startup_runtime_status()' in source
