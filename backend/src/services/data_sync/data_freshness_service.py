"""Read-only freshness/cardinality probe for post-market derived datasets."""
from __future__ import annotations

from datetime import date
from typing import Any

from src.infrastructure.metrics import record_derived_data_freshness
from src.infrastructure.postgres import fetch_one
from src.infrastructure.sql_identifiers import require_identifier, require_table


DERIVED_DATASETS: dict[str, tuple[str, str]] = {
    "factor_snapshot_documents": ("factor_snapshot_documents", "factor_date"),
    "factor_snapshots": ("ts_factor_snapshots", "factor_date"),
    "daily_returns": ("daily_returns", "trade_date"),
    "market_returns": ("market_returns", "trade_date"),
    "factor_exposures": ("factor_exposures", "trade_date"),
    "factor_returns": ("factor_returns", "trade_date"),
    "factor_covariance": ("factor_covariance", "trade_date"),
    "specific_returns": ("specific_returns", "trade_date"),
    "specific_risk": ("specific_risk", "trade_date"),
    "factor_validation": ("factor_validation_daily_stats", "trade_date"),
    "factor_direction_monitor": ("factor_direction_monitor_snapshots", "as_of"),
}


def collect_derived_data_freshness() -> dict[str, Any]:
    datasets: dict[str, dict[str, Any]] = {}
    missing: list[str] = []
    allowed_tables = {table for table, _column in DERIVED_DATASETS.values()}
    for name, (raw_table, raw_column) in DERIVED_DATASETS.items():
        table = require_table(raw_table, allowed=allowed_tables)
        column = require_identifier(raw_column, kind="column")
        try:
            row = fetch_one(
                f"""
                WITH latest AS (SELECT MAX({column}) AS latest_date FROM {table})
                SELECT latest.latest_date,
                       (SELECT COUNT(*) FROM {table} WHERE {column} = latest.latest_date) AS row_count
                FROM latest
                """
            ) or {}
            latest = row.get("latest_date")
            latest_date = latest if isinstance(latest, date) else None
            row_count = int(row.get("row_count") or 0) if latest_date is not None else 0
            datasets[name] = {
                "latest_date": latest_date.isoformat() if latest_date else None,
                "row_count": row_count,
                "status": "known" if latest_date is not None else "missing",
            }
            record_derived_data_freshness(
                name,
                latest_ordinal=latest_date.toordinal() if latest_date else None,
                row_count=row_count if latest_date else None,
            )
            if latest_date is None:
                missing.append(name)
        except Exception as exc:  # noqa: BLE001 - each metric is independent and explicitly unknown
            datasets[name] = {
                "latest_date": None,
                "row_count": None,
                "status": "unknown",
                "error_type": type(exc).__name__,
            }
            record_derived_data_freshness(name, latest_ordinal=None, row_count=None)
            missing.append(name)
    return {
        "status": "ok" if not missing else "partial",
        "datasets": datasets,
        "missing": missing,
        "dataset_count": len(DERIVED_DATASETS),
        "known_count": len(DERIVED_DATASETS) - len(missing),
        "read_only": True,
    }


__all__ = ["DERIVED_DATASETS", "collect_derived_data_freshness"]
