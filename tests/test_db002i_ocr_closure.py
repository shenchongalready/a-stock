from pathlib import Path

import pytest
from fastapi.routing import APIRoute

from src.api.router import router
from src.repositories.clickhouse_store import (
    ClickHouseAnalyticsStore,
    ClickHouseHistoricalStore,
    clickhouse_adapter_status,
)
from src.services.ops.analytics_store_status_service import analytics_store_runtime_status


def _route_paths() -> set[str]:
    return {route.path for route in router.routes if isinstance(route, APIRoute)}


def test_ocr001_is_not_exposed_as_runtime_entry() -> None:
    routes = _route_paths()
    assert not any("ocr" in path.lower() for path in routes)

    web_sources = "\n".join(
        path.read_text(encoding="utf-8")
        for path in Path("web/src").rglob("*")
        if path.suffix in {".ts", ".tsx"}
    )
    assert "OCR" not in web_sources
    assert "截图导入" not in web_sources


def test_clickhouse_adapter_is_reserved_and_non_writing() -> None:
    status = clickhouse_adapter_status("")

    assert status["backend"] == "clickhouse"
    assert status["status"] == "reserved"
    assert status["reads_enabled"] is False
    assert status["writes_enabled"] is False
    assert status["historical_store"]["reads_enabled"] is False
    assert status["analytics_store"]["writes_enabled"] is False

    assert ClickHouseHistoricalStore().quote_table() == "daily_quotes"
    assert ClickHouseAnalyticsStore().factor_table() == "factor_snapshots"
    with pytest.raises(NotImplementedError, match="runtime reads and writes still use PostgreSQL/TimescaleDB"):
        ClickHouseHistoricalStore().count_quotes()


def test_runtime_analytics_store_keeps_timescale_primary() -> None:
    status = analytics_store_runtime_status()

    assert status["primary_backend"] == "timescale"
    assert status["primary"]["reads_enabled"] is True
    assert status["primary"]["writes_enabled"] is True
    assert status["primary"]["historical_store"]["quote_table"] == "ts_daily_quotes"
    assert status["primary"]["analytics_store"]["factor_table"] == "ts_factor_snapshots"
    assert status["reserved"]["clickhouse"]["writes_enabled"] is False
    assert status["duckdb_status"] == "retired"


def test_clickhouse_env_is_reserved_configuration_only() -> None:
    env_example = Path(".env.example").read_text(encoding="utf-8")

    assert "CLICKHOUSE_DSN=" in env_example
    assert "Leave empty until ClickHouse is formally enabled" in env_example
