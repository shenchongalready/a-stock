"""Success-only Redis cache with strict same-key producer single-flight."""

from __future__ import annotations

import hashlib
import json
import logging
import threading
import time
from typing import Any, Callable

from src.infrastructure.cache import _redis_client, get_json as cache_get_json
from src.infrastructure.provider_guard import acquire_provider_lock


logger = logging.getLogger(__name__)
_POLL_SECONDS = 0.02
_RENEW_MIN_SECONDS = 0.05


def load_success_singleflight(
    key: str,
    producer: Callable[[], Any],
    *,
    ttl_seconds: int,
    lock_ttl_seconds: int = 60,
) -> Any:
    """Return one complete producer result per key, failing open without Redis.

    A producer exception is never cached.  Contenders wait for the owner cache
    publication (or lock release after an exception), then retry acquisition.
    """

    cached = cache_get_json(key)
    if cached.hit:
        return cached.value
    client = _redis_client()
    if client is None:
        return producer()

    scope = hashlib.sha256(key.encode("utf-8")).hexdigest()[:32]
    while True:
        lock = acquire_provider_lock(
            "success_singleflight",
            scope,
            ttl_seconds=max(1, int(lock_ttl_seconds)),
        )
        if lock.degraded:
            return producer()
        if lock.acquired:
            heartbeat = _LeaseHeartbeat(client, lock)
            try:
                heartbeat.start()
                cached = cache_get_json(key)
                if cached.hit:
                    return cached.value
                value = producer()
                heartbeat.stop()
                _publish_if_owner(
                    client,
                    lock,
                    key,
                    value,
                    ttl_seconds=max(1, int(ttl_seconds)),
                )
                return value
            finally:
                heartbeat.stop()
                lock.release()

        wait_state = _wait_for_owner(key, lock.key, client)
        if wait_state is _REDIS_UNAVAILABLE:
            return producer()
        if wait_state is not _OWNER_RELEASED:
            return wait_state


_OWNER_RELEASED = object()
_REDIS_UNAVAILABLE = object()


def _wait_for_owner(key: str, lock_key: str, client: Any) -> Any:
    while True:
        cached = cache_get_json(key)
        if cached.hit:
            return cached.value
        try:
            if not client.get(lock_key):
                return _OWNER_RELEASED
        except Exception:  # noqa: BLE001 - Redis coordination must fail open
            return _REDIS_UNAVAILABLE
        time.sleep(_POLL_SECONDS)


class _LeaseHeartbeat:
    def __init__(self, client: Any, lock: Any) -> None:
        self._client = client
        self._lock = lock
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        interval = max(_RENEW_MIN_SECONDS, float(self._lock.ttl_seconds) / 3.0)
        self._thread = threading.Thread(
            target=self._run,
            args=(interval,),
            name="success-singleflight-renew",
            daemon=True,
        )
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        thread = self._thread
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout=max(1.0, float(self._lock.ttl_seconds)))
        self._thread = None

    def _run(self, interval: float) -> None:
        while not self._stop.wait(interval):
            if not _renew_if_owner(self._client, self._lock):
                return


def _renew_if_owner(client: Any, lock: Any) -> bool:
    script = """
    if redis.call('get', KEYS[1]) == ARGV[1] then
        return redis.call('expire', KEYS[1], ARGV[2])
    end
    return 0
    """
    try:
        return bool(
            client.eval(
                script,
                1,
                lock.key,
                lock.owner,
                max(1, int(lock.ttl_seconds)),
            )
        )
    except Exception:  # noqa: BLE001 - Redis outage preserves fail-open behavior
        return False


def _publish_if_owner(
    client: Any,
    lock: Any,
    key: str,
    value: Any,
    *,
    ttl_seconds: int,
) -> bool:
    script = """
    if redis.call('get', KEYS[1]) == ARGV[1] then
        redis.call('setex', KEYS[2], ARGV[2], ARGV[3])
        return 1
    end
    return 0
    """
    try:
        payload = json.dumps(value, ensure_ascii=False, default=str)
        return bool(
            client.eval(
                script,
                2,
                lock.key,
                key,
                lock.owner,
                max(1, int(ttl_seconds)),
                payload,
            )
        )
    except Exception:  # noqa: BLE001 - completed scan remains usable on outage
        logger.warning("success single-flight publish failed key=%s", key, exc_info=True)
        return False
