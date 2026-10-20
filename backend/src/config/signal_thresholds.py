"""Signal-event impact thresholds for :mod:`src.services.event.signal_event_service`.

SIGNAL-GOVERNANCE-001 externalizes market-signal impact buckets and generation
gates. Phase 1 keeps legacy values unchanged; Phase 2 only recalibrates buckets
whose live distribution proves the old threshold has lost discrimination.
"""
from __future__ import annotations

from src.config.domain_env import env_float


def _env_float(name: str, default: float) -> float:
    return env_float(name, default)


# Dragon-tiger net-buy impact: current HIGH=50,000,000 / MEDIUM=10,000,000 CNY;
# source legacy materiality heuristic for one-day exchange disclosure.
DRAGON_TIGER_NET_BUY_HIGH = _env_float("SIGNAL_DRAGON_TIGER_NET_BUY_HIGH", 50_000_000.0)
DRAGON_TIGER_NET_BUY_MEDIUM = _env_float("SIGNAL_DRAGON_TIGER_NET_BUY_MEDIUM", 10_000_000.0)

# Industry fund-flow impact: current HIGH=30,852,010,600 / MEDIUM=3,233,777,800
# CNY; source SIGNAL-GOVERNANCE-001 Phase 2 p90/p50 recalibration after the
# legacy 1,000,000,000 / 200,000,000 thresholds produced LOW=0% and HIGH=73.68%.
INDUSTRY_FUND_FLOW_MAIN_NET_HIGH = _env_float("SIGNAL_INDUSTRY_FUND_FLOW_MAIN_NET_HIGH", 30_852_010_600.0)
INDUSTRY_FUND_FLOW_MAIN_NET_MEDIUM = _env_float("SIGNAL_INDUSTRY_FUND_FLOW_MAIN_NET_MEDIUM", 3_233_777_800.0)

# Stock fund-flow impact: current HIGH=100,000,000 / MEDIUM=20,000,000 CNY.
# Both Eastmoney realtime and normalized Tushare daily storage are canonical yuan.
# Source: legacy materiality heuristic for single-stock main-money flow.
STOCK_FUND_FLOW_MAIN_NET_HIGH = _env_float("SIGNAL_STOCK_FUND_FLOW_MAIN_NET_HIGH", 100_000_000.0)
STOCK_FUND_FLOW_MAIN_NET_MEDIUM = _env_float("SIGNAL_STOCK_FUND_FLOW_MAIN_NET_MEDIUM", 20_000_000.0)

# THS hot-list impact: current HIGH=7% / MEDIUM=3% absolute pct change;
# source legacy heuristic tying attention signal to same-day price move.
HOT_PCT_CHANGE_HIGH = _env_float("SIGNAL_HOT_PCT_CHANGE_HIGH", 7.0)
HOT_PCT_CHANGE_MEDIUM = _env_float("SIGNAL_HOT_PCT_CHANGE_MEDIUM", 3.0)

# Margin financing signal generation and impact: current emit gate=1% absolute
# balance change, HIGH=8% / MEDIUM=3%; source legacy materiality heuristic.
MARGIN_BALANCE_CHANGE_EMIT_MIN = _env_float("SIGNAL_MARGIN_BALANCE_CHANGE_EMIT_MIN", 1.0)
MARGIN_BALANCE_CHANGE_HIGH = _env_float("SIGNAL_MARGIN_BALANCE_CHANGE_HIGH", 8.0)
MARGIN_BALANCE_CHANGE_MEDIUM = _env_float("SIGNAL_MARGIN_BALANCE_CHANGE_MEDIUM", 3.0)

# Holder-count signal generation and impact: current emit gate=5% absolute
# holder-count change, HIGH=20% / MEDIUM=8%; source legacy materiality heuristic.
HOLDER_COUNT_CHANGE_EMIT_MIN = _env_float("SIGNAL_HOLDER_COUNT_CHANGE_EMIT_MIN", 5.0)
HOLDER_COUNT_CHANGE_HIGH = _env_float("SIGNAL_HOLDER_COUNT_CHANGE_HIGH", 20.0)
HOLDER_COUNT_CHANGE_MEDIUM = _env_float("SIGNAL_HOLDER_COUNT_CHANGE_MEDIUM", 8.0)

# Restricted-share unlock impact: current HIGH threshold=1,000,000,000 CNY,
# otherwise MEDIUM when a future unlock exists; source legacy pressure heuristic.
UNLOCK_MARKET_CAP_HIGH = _env_float("SIGNAL_UNLOCK_MARKET_CAP_HIGH", 1_000_000_000.0)

# Block-trade impact: current HIGH=300,000,000 / MEDIUM=50,000,000 CNY;
# source legacy materiality heuristic for aggregate block-trade amount.
BLOCK_TRADE_AMOUNT_HIGH = _env_float("SIGNAL_BLOCK_TRADE_AMOUNT_HIGH", 300_000_000.0)
BLOCK_TRADE_AMOUNT_MEDIUM = _env_float("SIGNAL_BLOCK_TRADE_AMOUNT_MEDIUM", 50_000_000.0)
