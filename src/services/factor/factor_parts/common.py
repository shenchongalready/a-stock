"""factor_service 共享基座（CONSOLIDATE T2-SLIMMING GFS-R3 拆分）。

imports + 因子权重/验证因子/中性化常量 + store 单例。各 part `from ...common import *`
取这些；逐字搬自原 factor_service.py，零逻辑改。
"""
from __future__ import annotations

import math
from datetime import date, datetime
from statistics import mean
from typing import Any

from sqlalchemy.exc import SQLAlchemyError

from src.config import factor_anchors as anchors
from src.config import risk_model_config as risk_cfg
from src.repositories.fundamental_store import FundamentalStore
from src.repositories import risk_model_repository
from src.repositories.timescale_store import TimescaleAnalyticsStore, TimescaleHistoricalStore
from src.quant.risk_model.neutralization import neutralize_signal_by_risk_exposures, risk_model_neutralization_factor_names
from src.services.event_query_service import list_event_impacts
from src.services.factor.factor_science_transparency_service import (
    factor_science_predictive_evidence_for_factor,
    factor_science_predictive_evidence_payload,
)
from src.services.market.market_data_service import list_daily_basic, list_daily_quotes
from src.services.market.market_regime_service import BASE_FACTOR_WEIGHTS, compute_market_regime
from src.services.market.price_adjustment_service import load_adjusted_quotes
from src.services.fundamental.fundamental_score_service import compute_academic_fundamental_scores_from_rows
from src.services.stock.stock_metadata_service import get_stock_metadata
from src.services.market.tradable_universe_service import tradable_snapshot


FACTOR_WEIGHTS: dict[str, float] = BASE_FACTOR_WEIGHTS
_TIMESCALE_STORE = TimescaleHistoricalStore()
_TIMESCALE_ANALYTICS = TimescaleAnalyticsStore()
_FUNDAMENTAL_STORE = FundamentalStore()

VALIDATION_FACTORS: dict[str, dict[str, Any]] = {
    "pe_ttm": {"source": "daily_basic", "column": "pe_ttm", "higher_is_better": False},
    "pb": {"source": "daily_basic", "column": "pb", "higher_is_better": False},
    "ps_ttm": {"source": "daily_basic", "column": "ps_ttm", "higher_is_better": False},
    "turnover_rate": {"source": "daily_basic", "column": "turnover_rate", "higher_is_better": True},
    "volume_ratio": {"source": "daily_basic", "column": "volume_ratio", "higher_is_better": True},
    "momentum_20d": {"source": "daily_quotes", "higher_is_better": True, "lookback": 20},
    "momentum_60d": {"source": "daily_quotes", "higher_is_better": True, "lookback": 60},
}

NEUTRALIZATION_CAP_BINS = 5
NEUTRALIZATION_MIN_CELL_SAMPLES = 3
NEUTRALIZATION_EXEMPT_FACTORS = {"total_mv", "circ_mv", "market_cap", "float_mv", "industry"}

MISSING_FACTOR_ACTIONS: dict[str, dict[str, Any]] = {
    "quality": {
        "label": "盈利质量",
        "tables": ["financial_indicators", "cashflow_statements"],
        "actions": ["sync_financial_indicator", "sync_cashflow"],
        "reason": "需要 ROE、毛利率、净利率、经营现金流等字段。",
    },
    "growth": {
        "label": "成长",
        "tables": ["income_statements"],
        "actions": ["sync_income"],
        "reason": "需要收入和归母净利润同比口径。",
    },
    "leverage": {
        "label": "杠杆风险",
        "tables": ["financial_indicators", "balance_sheets"],
        "actions": ["sync_financial_indicator", "sync_balance_sheet"],
        "reason": "需要资产负债率、流动比率、速动比率，或用资产负债表推导。",
    },
    "momentum": {
        "label": "趋势动量",
        "tables": ["daily_quotes", "adj_factors"],
        "actions": ["sync_daily_quotes", "sync_adj_factor"],
        "reason": "需要足够的日线行情和复权因子。",
    },
    "liquidity": {
        "label": "流动性",
        "tables": ["daily_basic"],
        "actions": ["sync_daily_basic"],
        "reason": "需要换手率和量比。",
    },
    "dividend_adjustment": {
        "label": "分红除权",
        "tables": ["adj_factors"],
        "actions": ["sync_adj_factor"],
        "reason": "需要复权因子校正除权除息对连续价格序列的影响。",
    },
}



__all__ = [
    "math", "date", "datetime", "mean", "Any", "SQLAlchemyError", "anchors", "risk_cfg",
    "FundamentalStore", "risk_model_repository", "TimescaleAnalyticsStore",
    "TimescaleHistoricalStore", "neutralize_signal_by_risk_exposures",
    "risk_model_neutralization_factor_names", "list_event_impacts",
    "factor_science_predictive_evidence_for_factor", "factor_science_predictive_evidence_payload",
    "list_daily_basic", "list_daily_quotes", "BASE_FACTOR_WEIGHTS", "compute_market_regime",
    "load_adjusted_quotes", "compute_academic_fundamental_scores_from_rows", "get_stock_metadata",
    "tradable_snapshot",
    "FACTOR_WEIGHTS", "_TIMESCALE_STORE", "_TIMESCALE_ANALYTICS", "_FUNDAMENTAL_STORE",
    "VALIDATION_FACTORS", "NEUTRALIZATION_CAP_BINS", "NEUTRALIZATION_MIN_CELL_SAMPLES",
    "NEUTRALIZATION_EXEMPT_FACTORS", "MISSING_FACTOR_ACTIONS",
]
