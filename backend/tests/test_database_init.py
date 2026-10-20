import pytest

from src.infrastructure.postgres import postgres_health, session_scope

# QA-1(B1·2026-07-10):真库写测·标 integration(原未标=默认收集·DB 缺静默 skip=fake-green)
pytestmark = pytest.mark.integration
from src.services.market.market_backfill_service import reconcile_stale_runs
from sqlalchemy import text


def test_reconcile_stale_runs_returns_real_update_counts(tmp_path, monkeypatch) -> None:
    health = postgres_health()
    if health.get("status") != "ok":
        import pytest

        pytest.skip(f"PostgreSQL unavailable: {health}")
    marker_date = "2026-06-05"
    with session_scope() as session:
        session.execute(
            text(
                """
                INSERT INTO data_sync_progress (dataset, trade_date, status)
                VALUES ('test_reconcile', CAST(:trade_date AS date), 'RUNNING')
                ON CONFLICT (dataset, trade_date) DO UPDATE SET status = 'RUNNING'
                """
            ),
            {"trade_date": marker_date},
        )
        session.execute(
            text(
                """
                INSERT INTO sync_jobs (job_type, status)
                VALUES ('test_reconcile', 'RUNNING')
                """
            )
        )

    try:
        result = reconcile_stale_runs()
    finally:
        with session_scope() as session:
            session.execute(text("DELETE FROM data_sync_progress WHERE dataset = 'test_reconcile'"))
            session.execute(text("DELETE FROM sync_jobs WHERE job_type = 'test_reconcile'"))

    assert result["progress_reclaimed"] >= 1
    assert result["jobs_reclaimed"] >= 1
