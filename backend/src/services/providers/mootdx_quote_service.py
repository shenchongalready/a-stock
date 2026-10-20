from __future__ import annotations

import logging
import time
from datetime import date, datetime
from typing import Any

from src.repositories.mootdx_provider import MOOTDX_SOURCE, MootdxProvider, MootdxProviderError
from src.services.data_sync.data_source_health_service import FAIL, OK, SLOW, record_source_health

logger = logging.getLogger(__name__)

PRICE_BASIS_INTRADAY_1M = "INTRADAY_1M"
MOOTDX_SOURCE_KEY = "mootdx"
MOOTDX_LABEL = "mootdx 通达信 TCP"
MOOTDX_CATEGORY = "quote"
MOOTDX_ENDPOINT = "tdx_tcp:7709"
SLOW_THRESHOLD_MS = 2_000


def _health_status(latency_ms: int) -> str:
    return OK if latency_ms < SLOW_THRESHOLD_MS else SLOW


def _record_ok(*, latency_ms: int, sample_size: int) -> None:
    record_source_health(
        source_key=MOOTDX_SOURCE_KEY,
        label=MOOTDX_LABEL,
        category=MOOTDX_CATEGORY,
        endpoint=MOOTDX_ENDPOINT,
        status=_health_status(latency_ms),
        latency_ms=latency_ms,
        sample_size=sample_size,
    )


def _record_fail(exc: Exception) -> None:
    record_source_health(
        source_key=MOOTDX_SOURCE_KEY,
        label=MOOTDX_LABEL,
        category=MOOTDX_CATEGORY,
        endpoint=MOOTDX_ENDPOINT,
        status=FAIL,
        error_message=str(exc)[:200],
    )


def fetch_latest_intraday_price(ts_code: str, *, timeout_seconds: int | float = 8) -> dict[str, Any] | None:
    t0 = time.time()
    try:
        quote = MootdxProvider(timeout_seconds=timeout_seconds).fetch_latest_minute_price(ts_code)
        elapsed = int((time.time() - t0) * 1000)
        if quote is not None:
            _record_ok(latency_ms=elapsed, sample_size=1)
            return {
                **quote,
                "source": quote.get("source") or f"{MOOTDX_SOURCE}.1m",
                "price_basis": PRICE_BASIS_INTRADAY_1M,
            }
        _record_ok(latency_ms=elapsed, sample_size=0)
        return None
    except MootdxProviderError as exc:
        _record_fail(exc)
        logger.warning("mootdx minute quote unavailable ts_code=%s error=%s", ts_code, exc)
        return None


def fetch_mootdx_daily_quotes(
    ts_code: str,
    *,
    start_date: date | None = None,
    end_date: date | None = None,
    timeout_seconds: int | float = 8,
) -> list[dict[str, Any]]:
    t0 = time.time()
    try:
        rows = MootdxProvider(timeout_seconds=timeout_seconds).fetch_daily_quotes(
            ts_code,
            start_date=start_date,
            end_date=end_date,
        )
        elapsed = int((time.time() - t0) * 1000)
        _record_ok(latency_ms=elapsed, sample_size=len(rows))
        fetched_at = datetime.now().isoformat(timespec="seconds")
        return [{**row, "source": f"{MOOTDX_SOURCE}.daily", "fetched_at": fetched_at} for row in rows]
    except MootdxProviderError as exc:
        _record_fail(exc)
        raise
