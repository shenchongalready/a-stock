"""Governed defaults for transaction cost and capacity estimates."""

from __future__ import annotations

from datetime import date

from src.config.domain_env import env_choice, env_float, env_int


TCA_COMMISSION_RATE_BUY = env_float("TCA_COMMISSION_RATE_BUY", 0.0003)
TCA_COMMISSION_RATE_SELL = env_float("TCA_COMMISSION_RATE_SELL", 0.0003)
TCA_STAMP_TAX_RATE_SELL_BEFORE_20230828 = env_float("TCA_STAMP_TAX_RATE_SELL_BEFORE_20230828", 0.0010)
TCA_STAMP_TAX_RATE_SELL_AFTER_20230828 = env_float("TCA_STAMP_TAX_RATE_SELL_AFTER_20230828", 0.0005)
TCA_TRANSFER_RATE_BUY = env_float("TCA_TRANSFER_RATE_BUY", 0.0)
TCA_TRANSFER_RATE_SELL = env_float("TCA_TRANSFER_RATE_SELL", 0.0)
TCA_EXCHANGE_RATE_BUY = env_float("TCA_EXCHANGE_RATE_BUY", 0.0)
TCA_EXCHANGE_RATE_SELL = env_float("TCA_EXCHANGE_RATE_SELL", 0.0)
TCA_IMPACT_COEFFICIENT = env_float("TCA_IMPACT_COEFFICIENT", 0.5)
TCA_PARTICIPATION_CAP = env_float("TCA_PARTICIPATION_CAP", 0.10)
TCA_CAPACITY_QUANTILE = env_float("TCA_CAPACITY_QUANTILE", 0.05)
TCA_ADV_WINDOW_DAYS = env_int("TCA_ADV_WINDOW_DAYS", 20)
TCA_VOL_WINDOW_DAYS = env_int("TCA_VOL_WINDOW_DAYS", 60)
TCA_EXECUTION_DAYS = env_int("TCA_EXECUTION_DAYS", 1)
TCA_SPREAD_METHOD = env_choice("TCA_SPREAD_METHOD", "high_low_proxy", allowed=("high_low_proxy", "off"))
TCA_BACKTEST_COST_MODE = env_choice("TCA_BACKTEST_COST_MODE", "legacy_flat", allowed=("legacy_flat", "componentized"))
TCA_OPTIMIZER_COST_MODE = env_choice("TCA_OPTIMIZER_COST_MODE", "off", allowed=("off", "on"))
TCA_OPTIMIZER_PARTICIPATION_CONSTRAINT = env_choice("TCA_OPTIMIZER_PARTICIPATION_CONSTRAINT", "off", allowed=("off", "on"))

TCA_STAMP_TAX_CHANGE_DATE = date(2023, 8, 28)

if TCA_ADV_WINDOW_DAYS <= 0 or TCA_VOL_WINDOW_DAYS <= 1 or TCA_EXECUTION_DAYS <= 0:
    raise ValueError("TCA windows and execution days must be positive")
if not 0 <= TCA_PARTICIPATION_CAP <= 1:
    raise ValueError("TCA_PARTICIPATION_CAP must be between 0 and 1")
if not 0 <= TCA_CAPACITY_QUANTILE <= 1:
    raise ValueError("TCA_CAPACITY_QUANTILE must be between 0 and 1")
