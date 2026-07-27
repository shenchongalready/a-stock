from __future__ import annotations

from src.config.settings import settings
from src.repositories.clickhouse_store import clickhouse_adapter_status
from src.repositories.timescale_store import TimescaleAnalyticsStore, TimescaleHistoricalStore


def analytics_store_runtime_status() -> dict:
    historical = TimescaleHistoricalStore()
    analytics = TimescaleAnalyticsStore()
    return {
        "primary_backend": "timescale",
        "primary": {
            "backend": "timescale",
            "status": "active",
            "reads_enabled": True,
            "writes_enabled": True,
            "historical_store": {
                "quote_table": historical.quote_table(),
                "daily_basic_table": historical.daily_basic_table(),
                "adj_factor_table": historical.adj_factor_table(),
                "stock_fund_flow_table": historical.stock_fund_flow_table(),
                "dragon_tiger_table": historical.dragon_tiger_table(),
            },
            "analytics_store": {
                "factor_table": analytics.factor_table(),
                "event_return_table": analytics.event_return_table(),
                "backtest_run_table": analytics.backtest_run_table(),
            },
        },
        "reserved": {
            "clickhouse": clickhouse_adapter_status(settings.clickhouse_dsn),
        },
        "duckdb_status": "retired",
    }
