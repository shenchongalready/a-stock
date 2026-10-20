"""Redis-backed success-only short cache with fail-open single-flight."""
from __future__ import annotations

import hashlib
import time
from dataclasses import dataclass
from typing import Any, Callable

from src.config.live_cache_config import (
    LIVE_CACHE_SINGLE_FLIGHT_TTL_SECONDS,
    LIVE_CACHE_SINGLE_FLIGHT_WAIT_SECONDS,
)
from src.infrastructure.cache import _redis_client, get_json as cache_get_json, set_json as cache_set_json
from src.infrastructure.provider_guard import ProviderLock, acquire_provider_lock


@dataclass(frozen=True)
class LiveCacheResult:
    value: Any
    hit: bool
    cache_written: bool = False
    waited: bool = False
    degraded: bool = False


def load_live_success(
    key: str,
    producer: Callable[[], Any],
    *,
    ttl_seconds: int,
    is_success: Callable[[Any], bool],
) -> LiveCacheResult:
    """Return cached success or run one producer across processes.

    Failed/degraded values are returned to the caller but never cached. Redis failures are
    fail-open: the request still runs its producer and preserves the provider fallback path.
    """
    cached = _read_success(key, is_success)
    if cached is not None:
        return LiveCacheResult(value=cached, hit=True)

    deadline = time.monotonic() + LIVE_CACHE_SINGLE_FLIGHT_WAIT_SECONDS
    waited = False
    while True:
        lock = acquire_provider_lock(
            "live_cache",
            hashlib.sha256(key.encode("utf-8")).hexdigest()[:24],
            ttl_seconds=LIVE_CACHE_SINGLE_FLIGHT_TTL_SECONDS,
        )
        if lock.acquired:
            return _produce_under_lock(
                lock,
                key,
                producer,
                ttl_seconds=ttl_seconds,
                is_success=is_success,
                waited=waited,
            )
        waited = True
        cached = _wait_for_cache_or_unlock(key, lock, deadline=deadline, is_success=is_success)
        if cached is not None:
            return LiveCacheResult(value=cached, hit=True, waited=True)
        if time.monotonic() >= deadline:
            # A wedged/slow owner must not make the endpoint unavailable. This can duplicate
            # one upstream call after the bounded wait, but keeps Redis coordination advisory.
            value = producer()
            cache_written = bool(
                is_success(value) and cache_set_json(key, value, ttl_seconds=max(1, int(ttl_seconds)))
            )
            return LiveCacheResult(
                value=value,
                hit=False,
                cache_written=cache_written,
                waited=True,
                degraded=True,
            )


def _produce_under_lock(
    lock: ProviderLock,
    key: str,
    producer: Callable[[], Any],
    *,
    ttl_seconds: int,
    is_success: Callable[[Any], bool],
    waited: bool,
) -> LiveCacheResult:
    try:
        cached = _read_success(key, is_success)
        if cached is not None:
            return LiveCacheResult(value=cached, hit=True, waited=waited, degraded=lock.degraded)
        value = producer()
        cache_written = bool(
            is_success(value) and cache_set_json(key, value, ttl_seconds=max(1, int(ttl_seconds)))
        )
        return LiveCacheResult(
            value=value,
            hit=False,
            cache_written=cache_written,
            waited=waited,
            degraded=lock.degraded,
        )
    finally:
        lock.release()


def _read_success(key: str, is_success: Callable[[Any], bool]) -> Any | None:
    read = cache_get_json(key)
    return read.value if read.hit and is_success(read.value) else None


def _wait_for_cache_or_unlock(
    key: str,
    lock: ProviderLock,
    *,
    deadline: float,
    is_success: Callable[[Any], bool],
) -> Any | None:
    client = _redis_client()
    while time.monotonic() < deadline:
        cached = _read_success(key, is_success)
        if cached is not None:
            return cached
        if not client:
            return None
        try:
            if not client.get(lock.key):
                return None
        except Exception:  # noqa: BLE001 - coordination is advisory and fails open
            return None
        time.sleep(0.02)
    return None
