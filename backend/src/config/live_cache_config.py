"""Short shared-cache policy for live provider request paths."""
from __future__ import annotations

from src.config.domain_env import env_float, env_int


def _positive_int(name: str, default: int) -> int:
    value = env_int(name, default)
    if value <= 0:
        raise ValueError(f"{name} must be > 0")
    return value


def _positive_float(name: str, default: float) -> float:
    value = env_float(name, default)
    if value <= 0:
        raise ValueError(f"{name} must be > 0")
    return value


REALTIME_QUOTE_CACHE_TTL_SECONDS = _positive_int("REALTIME_QUOTE_CACHE_TTL_SECONDS", 2)
INTRADAY_QUOTE_CACHE_TTL_SECONDS = _positive_int("INTRADAY_QUOTE_CACHE_TTL_SECONDS", 15)
INDUSTRY_FUND_FLOW_LIVE_CACHE_TTL_SECONDS = _positive_int(
    "INDUSTRY_FUND_FLOW_LIVE_CACHE_TTL_SECONDS", 20
)
THS_HOT_RAW_CACHE_TTL_SECONDS = _positive_int("THS_HOT_RAW_CACHE_TTL_SECONDS", 60)
LIVE_CACHE_SINGLE_FLIGHT_TTL_SECONDS = _positive_int("LIVE_CACHE_SINGLE_FLIGHT_TTL_SECONDS", 15)
LIVE_CACHE_SINGLE_FLIGHT_WAIT_SECONDS = _positive_float("LIVE_CACHE_SINGLE_FLIGHT_WAIT_SECONDS", 8.0)
