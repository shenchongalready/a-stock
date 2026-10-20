"""Governed thresholds for data freshness and coverage gates.

Defaults mirror the pre-existing ops dashboard lag policy:
trade-date datasets warn as soon as they lag the latest open trade date, while
financial-statement datasets use the existing 220d freshness target plus 30d
warning tolerance.
"""
from __future__ import annotations

from src.config.domain_env import env_float, env_int


DATA_QUALITY_TRADE_WARN_TOLERANCE = env_int("DATA_QUALITY_TRADE_WARN_TOLERANCE", 0)
DATA_QUALITY_FINANCIAL_WARN_TOLERANCE = env_int("DATA_QUALITY_FINANCIAL_WARN_TOLERANCE", 30)
DATA_QUALITY_FINANCIAL_FRESHNESS_WINDOW_DAYS = env_int("DATA_QUALITY_FINANCIAL_FRESHNESS_WINDOW_DAYS", 220)
DATA_QUALITY_DEFAULT_REQUIRED_WINDOW_DAYS = env_int("DATA_QUALITY_DEFAULT_REQUIRED_WINDOW_DAYS", 5)
DATA_QUALITY_MIN_COVERAGE_RATIO = env_float("DATA_QUALITY_MIN_COVERAGE_RATIO", 1.0)

if DATA_QUALITY_TRADE_WARN_TOLERANCE < 0:
    raise ValueError("DATA_QUALITY_TRADE_WARN_TOLERANCE must be >= 0")
if DATA_QUALITY_FINANCIAL_WARN_TOLERANCE < 0:
    raise ValueError("DATA_QUALITY_FINANCIAL_WARN_TOLERANCE must be >= 0")


# DATA-SOURCE-STRATEGY-001 P1-a：物理约束 anomaly(admit+flag+WARN、**正交 grade/status**、不改值)。
# 每数据集声明物理违例：{label, predicate(SQL 违例条件、**config 常量非外部输入**), value_expr(样本展示值)}。
# 谓词对 NULL 求值为 NULL(非 TRUE) → **NULL 行自动不计**(NULL=覆盖维、非 anomaly)。扫 latest trade_date、只 COUNT+样本。
# dataset key 对齐 dataset_specs()(daily→ts_daily_quotes / daily_basic→ts_daily_basic / adj_factors→ts_adj_factors)。
DATA_QUALITY_ANOMALY_SAMPLE_LIMIT = env_int("DATA_QUALITY_ANOMALY_SAMPLE_LIMIT", 5)
DATA_QUALITY_PHYSICAL_BOUNDS: dict[str, list[dict[str, str]]] = {
    "daily": [
        {"label": "close_nonpositive", "predicate": "close <= 0", "value_expr": "close::text"},
        {"label": "open_nonpositive", "predicate": "open <= 0", "value_expr": "open::text"},
        {"label": "high_nonpositive", "predicate": "high <= 0", "value_expr": "high::text"},
        {"label": "low_nonpositive", "predicate": "low <= 0", "value_expr": "low::text"},
        {"label": "vol_negative", "predicate": "vol < 0", "value_expr": "vol::text"},
        {"label": "amount_negative", "predicate": "amount < 0", "value_expr": "amount::text"},
        {"label": "ohlc_inverted", "predicate": "high < low", "value_expr": "high::text || '/' || low::text"},
    ],
    "daily_basic": [
        {"label": "total_mv_nonpositive", "predicate": "total_mv <= 0", "value_expr": "total_mv::text"},
        {"label": "circ_mv_nonpositive", "predicate": "circ_mv <= 0", "value_expr": "circ_mv::text"},
    ],
    "adj_factors": [
        {"label": "adj_factor_nonpositive", "predicate": "adj_factor <= 0", "value_expr": "adj_factor::text"},
    ],
}

if DATA_QUALITY_ANOMALY_SAMPLE_LIMIT <= 0:
    raise ValueError("DATA_QUALITY_ANOMALY_SAMPLE_LIMIT must be > 0")


# DATA-SOURCE-STRATEGY-001 P1-b：板块感知涨跌停越界 anomaly(flag-only、正交、仅 daily)。
# ts_daily_limits(迁移 075)按 (ts_code, trade_date) 是**真实板块限价**(自动覆盖 ST±5%/主板±10%/创业科创±20%、
# 不用前端硬编码板块);q=ts_daily_quotes、l=ts_daily_limits **INNER JOIN** → 无 limit 行(停牌/次新无限)自动不参与=skip;
# 谓词带 IS NOT NULL → NULL limit 也 skip;连板真极端在 [down,up] 区间内 → 不 flag。谓词/value_expr 是 config 常量。
DATA_QUALITY_LIMIT_TABLE = "ts_daily_limits"
DATA_QUALITY_LIMIT_BREACH_BOUNDS: list[dict[str, str]] = [
    {
        "label": "close_above_up_limit",
        "predicate": "q.close > l.up_limit AND l.up_limit IS NOT NULL",
        "value_expr": "q.close::text || '>' || l.up_limit::text",
    },
    {
        "label": "close_below_down_limit",
        "predicate": "q.close < l.down_limit AND l.down_limit IS NOT NULL",
        "value_expr": "q.close::text || '<' || l.down_limit::text",
    },
]
