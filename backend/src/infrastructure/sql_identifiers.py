from __future__ import annotations

import re
from collections.abc import Iterable


_IDENTIFIER_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")

TIMESCALE_TABLES = {
    "ts_daily_quotes": {"trade_date", "ts_code"},
    "ts_index_daily": {"trade_date", "ts_code"},
    "ts_daily_basic": {"trade_date", "ts_code"},
    "ts_adj_factors": {"trade_date", "ts_code"},
    "ts_stock_fund_flows": {"trade_date", "ts_code"},
    "ts_stock_fund_flow_minutes": {"trade_time", "ts_code"},
    "ts_ths_hot_stocks": {"snapshot_time", "ts_code"},
    "ts_dragon_tiger_details": {"trade_date", "ts_code"},
    "ts_dragon_tiger_seats": {"trade_date", "ts_code"},
    "ts_factor_snapshots": {"factor_date", "ts_code"},
    "ts_event_returns": {"event_time", "ts_code"},
    "ts_backtest_runs": {"run_at", "ts_code"},
    "ts_backtest_equity_points": {"point_date", "ts_code"},
}

FUNDAMENTAL_TABLES = {
    "financial_indicators": {"ann_date", "end_date", "report_type", "ts_code", "update_flag"},
    "income_statements": {
        "admin_exp",
        "ann_date",
        "end_date",
        "n_income",
        "n_income_attr_p",
        "oper_cost",
        "operate_profit",
        "report_type",
        "revenue",
        "sell_exp",
        "total_profit",
        "total_revenue",
        "ts_code",
        "update_flag",
    },
    "balance_sheets": {
        "accounts_receiv",
        "ann_date",
        "end_date",
        "fix_assets",
        "inventories",
        "money_cap",
        "report_type",
        "surplus_rese",
        "total_assets",
        "total_cur_assets",
        "total_cur_liab",
        "total_hldr_eqy_inc_min_int",
        "total_liab",
        "ts_code",
        "undistr_porfit",
        "update_flag",
    },
    "cashflow_statements": {
        "ann_date",
        "c_fr_sale_sg",
        "depr_fa_coga_dpba",
        "end_date",
        "free_cashflow",
        "n_cash_flows_fnc_act",
        "n_cashflow_act",
        "n_cashflow_inv_act",
        "report_type",
        "ts_code",
        "update_flag",
    },
}

MARKET_DATASET_TABLES = {
    "fund_daily": {"trade_date", "ts_code"},
    "ts_daily_limits": {"trade_date", "ts_code"},  # data_lag 追踪 stk_limit 数据集(DATASET_TABLE);plain 表、有 ts_code/trade_date
}

SERVICE_TABLES = {
    "stock_metadata": {
        "ts_code",
        "symbol",
        "name",
        "area",
        "industry",
        "market",
        "list_date",
        "is_hs",
        "sw_industry_l1",
        "sw_industry_l2",
        "sw_industry_l3",
    },
    # _run_loop (market_backfill_parts/runner.py) writes these progress columns via _update_job;
    # "updated_at" was a phantom (no such column) and total_days/done_days/fail_days/total_rows were
    # missing → _update_job(total_days=...) at runner:69 raised, aborting EVERY _run_loop sync.
    "sync_jobs": {"status", "error_message", "finished_at", "total_days", "done_days", "fail_days", "total_rows"},
    "trade_plans": {
        "status",
        "plan_price",
        "position_pct",
        "position_shares",
        "stop_loss_price",
        "take_profit_price",
        "valid_until",
        "rationale",
        "linked_trade_id",
        "filled_at",
        "filled_price",
        "realized_pnl",
        "realized_pnl_ratio",
        "evaluated_at",
        "updated_at",
    },
    "alert_rules": {
        "status",
        "comparator",
        "threshold_value",
        "params",
        "cooldown_seconds",
        "notify_channels",
        "valid_until",
        "last_evaluated_at",
        "last_eval_price",
        "last_distance_pct",
        "last_triggered_at",
        "updated_at",
    },
    "action_queue": {"status", "priority", "acked_at", "resolved_at", "updated_at"},
    "themes": {"name", "name_en", "category", "parent_id", "description", "sort_order", "status", "updated_at"},
    "watchlist_groups": {"name", "description", "kind", "theme_id", "sort_order", "status", "updated_at"},
    "investment_accounts": {
        "broker_name",
        "account_name",
        "account_no_masked",
        "account_type",
        "currency",
        "status",
    },
    "research_portfolios": {"name", "benchmark", "currency", "description", "constraints", "status"},
}

ALLOWED_TABLE_COLUMNS: dict[str, set[str]] = {
    **TIMESCALE_TABLES,
    **FUNDAMENTAL_TABLES,
    **MARKET_DATASET_TABLES,
    **SERVICE_TABLES,
}


def require_identifier(value: str, *, kind: str = "identifier") -> str:
    identifier = str(value)
    if not _IDENTIFIER_RE.match(identifier):
        raise ValueError(f"unsafe SQL {kind}: {value}")
    return identifier


def require_table(table: str, *, allowed: Iterable[str] | None = None) -> str:
    table_name = require_identifier(table, kind="table")
    allowed_tables = set(allowed) if allowed is not None else set(ALLOWED_TABLE_COLUMNS)
    if table_name not in allowed_tables:
        raise ValueError(f"unsupported SQL table: {table}")
    return table_name


def require_column(table: str, column: str, *, allowed: Iterable[str] | None = None) -> str:
    table_name = require_table(table)
    column_name = require_identifier(column, kind="column")
    allowed_columns = set(allowed) if allowed is not None else ALLOWED_TABLE_COLUMNS.get(table_name, set())
    if column_name not in allowed_columns:
        raise ValueError(f"unsupported SQL column for {table_name}: {column}")
    return column_name


def require_columns(table: str, columns: Iterable[str], *, allowed: Iterable[str] | None = None) -> list[str]:
    return [require_column(table, column, allowed=allowed) for column in columns]


def require_discovered_table(table: str, discovered_tables: Iterable[str]) -> str:
    return require_table(table, allowed=set(discovered_tables))


def quote_identifier(identifier: str) -> str:
    return '"' + require_identifier(identifier).replace('"', '""') + '"'
