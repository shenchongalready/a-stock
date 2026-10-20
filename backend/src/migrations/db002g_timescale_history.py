from __future__ import annotations

import argparse
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import text

from src.infrastructure.postgres import session_scope


TABLES: dict[str, dict[str, Any]] = {
    "daily_quotes": {
        "source": "daily_quotes",
        "target": "ts_daily_quotes",
        "columns": ["ts_code", "trade_date", "open", "high", "low", "close", "pre_close", "pct_chg", "vol", "amount"],
        "conflict": ["ts_code", "trade_date"],
        "updates": ["open", "high", "low", "close", "pre_close", "pct_chg", "vol", "amount", "ingest_batch_id"],
    },
    "daily_basic": {
        "source": "daily_basic",
        "target": "ts_daily_basic",
        "columns": [
            "ts_code",
            "trade_date",
            "close",
            "turnover_rate",
            "turnover_rate_f",
            "volume_ratio",
            "pe",
            "pe_ttm",
            "pb",
            "ps",
            "ps_ttm",
            "dv_ratio",
            "dv_ttm",
            "total_share",
            "float_share",
            "free_share",
            "total_mv",
            "circ_mv",
        ],
        "conflict": ["ts_code", "trade_date"],
        "updates": [
            "close",
            "turnover_rate",
            "turnover_rate_f",
            "volume_ratio",
            "pe",
            "pe_ttm",
            "pb",
            "ps",
            "ps_ttm",
            "dv_ratio",
            "dv_ttm",
            "total_share",
            "float_share",
            "free_share",
            "total_mv",
            "circ_mv",
            "ingest_batch_id",
        ],
    },
    "adj_factors": {
        "source": "adj_factors",
        "target": "ts_adj_factors",
        "columns": ["ts_code", "trade_date", "adj_factor"],
        "conflict": ["ts_code", "trade_date"],
        "updates": ["adj_factor", "ingest_batch_id"],
    },
}


def migrate_timescale_history(
    *,
    tables: list[str] | None = None,
    batch_size: int = 50_000,
    limit: int | None = None,
    dry_run: bool = False,
) -> dict[str, Any]:
    selected = _selected_tables(tables)
    batch_key = f"db002g-history-{datetime.now(timezone.utc).strftime('%Y%m%d_%H%M%S')}"
    return {
        "batch_key": batch_key,
        "retired": True,
        "reason": "DB-002G DuckDB source replay is retired; use provider backfill/sync tasks and Timescale reconciliation instead.",
        "tables": selected,
        "dry_run": dry_run,
        "batch_size": batch_size,
        "limit": limit,
        "source_count": 0,
        "synced": 0,
        "results": {
            table_key: {
                "source": TABLES[table_key]["source"],
                "target": TABLES[table_key]["target"],
                "source_count": 0,
                "synced": 0,
                "retired": True,
            }
            for table_key in selected
        },
    }


def _selected_tables(tables: list[str] | None) -> list[str]:
    if not tables:
        return list(TABLES)
    unknown = sorted(set(tables) - set(TABLES))
    if unknown:
        raise ValueError(f"unknown DB-002G history table(s): {', '.join(unknown)}")
    return tables


def _bulk_upsert(spec: dict[str, Any], payload: list[dict[str, Any]]) -> None:
    if not payload:
        return
    columns = [*spec["columns"], "ingest_batch_id"]
    column_sql = ", ".join(columns)
    values_sql = ", ".join(f":{column}" for column in columns)
    conflict_sql = ", ".join(spec["conflict"])
    update_sql = ", ".join(f"{column} = EXCLUDED.{column}" for column in spec["updates"])
    statement = text(
        f"""
        INSERT INTO {spec['target']} ({column_sql})
        VALUES ({values_sql})
        ON CONFLICT ({conflict_sql}) DO UPDATE SET
            {update_sql}
        """
    )
    with session_scope() as session:
        session.execute(statement, payload)


def main() -> None:
    parser = argparse.ArgumentParser(description="Report retired DB-002G history replay status.")
    parser.add_argument("--tables", default="", help="Comma separated: daily_quotes,daily_basic,adj_factors")
    parser.add_argument("--batch-size", type=int, default=50_000)
    parser.add_argument("--limit", type=int, default=None)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    tables = [item.strip() for item in args.tables.split(",") if item.strip()] or None
    result = migrate_timescale_history(
        tables=tables,
        batch_size=args.batch_size,
        limit=args.limit,
        dry_run=args.dry_run,
    )
    import json

    print(json.dumps(result, ensure_ascii=False, indent=2, default=str))


if __name__ == "__main__":
    main()
