from __future__ import annotations

import json
import logging
import socket
import threading
import time
from contextvars import ContextVar, Token
from dataclasses import dataclass
from typing import Any, Callable
from urllib.parse import urlsplit

from src.config.settings import settings


CACHE_PREFIX = "a_stock:cache:v1"
_REDIS_CLIENT: Any | None = None
_REDIS_UNAVAILABLE = object()
_REDIS_UNAVAILABLE_UNTIL = 0.0
_REDIS_LAST_ERROR: str | None = None
_REDIS_CLIENT_LOCK = threading.Lock()
REDIS_CIRCUIT_BREAKER_SECONDS = 30
logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class CacheRead:
    hit: bool
    value: Any = None
    error: str | None = None


@dataclass(frozen=True)
class RedisClientBudget:
    connect_timeout_seconds: float
    read_timeout_seconds: float
    pool_wait_timeout_seconds: float
    total_timeout_seconds: float
    max_retries: int = 0


def cache_key(namespace: str, *parts: Any) -> str:
    cleaned = [str(namespace).strip().replace(" ", "_")]
    cleaned.extend(str(part).strip().replace(" ", "_") for part in parts if part is not None and str(part).strip())
    return ":".join([CACHE_PREFIX, *cleaned])


def _observe_lookup(read: CacheRead) -> CacheRead:
    """B-P1-8 ①a 中央钩:进程内 hit/miss 计数 + contextvar 请求累加(观测层绝不破缓存读)。"""
    try:
        from src.infrastructure.metrics import record_cache_lookup

        record_cache_lookup(read.hit)
    except Exception:  # noqa: BLE001
        pass
    return read


def get_json(key: str) -> CacheRead:
    client = _redis_client()
    if not client:
        return _observe_lookup(CacheRead(hit=False, error="redis unavailable"))
    try:
        raw = client.get(key)
        if raw in (None, ""):
            return _observe_lookup(CacheRead(hit=False))
        return _observe_lookup(CacheRead(hit=True, value=json.loads(raw)))
    except Exception as exc:  # noqa: BLE001 - cache must never break reads
        _mark_redis_unavailable(exc)
        return _observe_lookup(CacheRead(hit=False, error="redis unavailable"))


def set_json(key: str, value: Any, *, ttl_seconds: int) -> bool:
    client = _redis_client()
    if not client:
        return False
    try:
        client.setex(key, max(1, int(ttl_seconds)), json.dumps(value, ensure_ascii=False, default=str))
        _record_cache_event("set", key=key)
        return True
    except Exception as exc:  # noqa: BLE001 - cache must never break writes
        _mark_redis_unavailable(exc)
        return False


def get_or_set_json(
    key: str,
    producer: Callable[[], Any],
    *,
    ttl_seconds: int,
) -> Any:
    started = time.perf_counter()
    cached = _get_json_and_record_lookup(key)
    if cached.hit:
        value = _with_cache_meta(
            cached.value,
            hit=True,
            key=key,
            ttl_seconds=ttl_seconds,
            elapsed_ms=(time.perf_counter() - started) * 1000,
        )
        return value
    value = producer()
    set_ok = set_json(key, value, ttl_seconds=ttl_seconds)
    return _with_cache_meta(
        value,
        hit=False,
        key=key,
        ttl_seconds=ttl_seconds,
        elapsed_ms=(time.perf_counter() - started) * 1000,
        set_ok=set_ok,
        error=cached.error,
    )


def cache_runtime_status() -> dict[str, Any]:
    client = _redis_client()
    if not client:
        retry_after = max(0.0, _REDIS_UNAVAILABLE_UNTIL - time.monotonic())
        status = {"available": False, "prefix": CACHE_PREFIX}
        if retry_after > 0:
            status["retry_after_seconds"] = round(retry_after, 3)
        if _REDIS_LAST_ERROR:
            status["error"] = _REDIS_LAST_ERROR
        return status
    try:
        info = client.hgetall(cache_key("stats")) or {}
        return {"available": True, "prefix": CACHE_PREFIX, "stats": info}
    except Exception as exc:  # noqa: BLE001
        _mark_redis_unavailable(exc)
        return {"available": False, "prefix": CACHE_PREFIX, "error": "redis unavailable"}


def _with_cache_meta(
    value: Any,
    *,
    hit: bool,
    key: str,
    ttl_seconds: int,
    elapsed_ms: float,
    set_ok: bool | None = None,
    error: str | None = None,
) -> Any:
    if not isinstance(value, dict):
        return value
    meta = {
        "hit": bool(hit),
        "key": key,
        "ttl_seconds": int(ttl_seconds),
        "elapsed_ms": round(float(elapsed_ms), 3),
    }
    if set_ok is not None:
        meta["set_ok"] = bool(set_ok)
    if error:
        meta["error"] = error
    return {**value, "redis_cache": meta}


def _record_cache_event(event: str, *, key: str) -> None:
    client = _redis_client()
    if not client:
        return
    try:
        stats_key = cache_key("stats")
        pipe = client.pipeline()
        pipe.hincrby(stats_key, f"{event}_count", 1)
        pipe.hset(stats_key, mapping={"last_event": event, "last_key": key})
        pipe.expire(stats_key, 7 * 24 * 60 * 60)
        pipe.execute()
    except Exception as exc:  # noqa: BLE001
        _mark_redis_unavailable(exc)
        return


def _get_json_and_record_lookup(key: str) -> CacheRead:
    client = _redis_client()
    if not client:
        return _observe_lookup(CacheRead(hit=False, error="redis unavailable"))
    try:
        raw = _redis_get_and_record_lookup(client, key)
        if raw in (None, ""):
            return _observe_lookup(CacheRead(hit=False))
        return _observe_lookup(CacheRead(hit=True, value=json.loads(raw)))
    except Exception as exc:  # noqa: BLE001 - cache must never break reads
        _mark_redis_unavailable(exc)
        return _observe_lookup(CacheRead(hit=False, error="redis unavailable"))


def _redis_get_and_record_lookup(client: Any, key: str) -> Any:
    if not hasattr(client, "eval"):
        raw = client.get(key)
        _record_cache_event("hit" if raw not in (None, "") else "miss", key=key)
        return raw
    stats_key = cache_key("stats")
    script = """
    local value = redis.call('get', KEYS[1])
    local event = 'miss'
    if value and value ~= '' then
        event = 'hit'
    end
    redis.call('hincrby', KEYS[2], event .. '_count', 1)
    redis.call('hset', KEYS[2], 'last_event', event, 'last_key', KEYS[1])
    redis.call('expire', KEYS[2], ARGV[1])
    return value
    """
    return client.eval(script, 2, key, stats_key, 7 * 24 * 60 * 60)


def _redis_client() -> Any | None:
    global _REDIS_CLIENT, _REDIS_LAST_ERROR, _REDIS_UNAVAILABLE_UNTIL
    if _REDIS_CLIENT is _REDIS_UNAVAILABLE:
        if time.monotonic() < _REDIS_UNAVAILABLE_UNTIL:
            return None
        _REDIS_CLIENT = None
    if _REDIS_CLIENT is not None:
        return _REDIS_CLIENT
    with _REDIS_CLIENT_LOCK:
        if _REDIS_CLIENT is _REDIS_UNAVAILABLE:
            if time.monotonic() < _REDIS_UNAVAILABLE_UNTIL:
                return None
            _REDIS_CLIENT = None
        if _REDIS_CLIENT is not None:
            return _REDIS_CLIENT
        try:
            client = _new_redis_client()
            client.ping()
            _REDIS_CLIENT = client
            _REDIS_UNAVAILABLE_UNTIL = 0.0
            _REDIS_LAST_ERROR = None
            return client
        except Exception as exc:  # noqa: BLE001
            _mark_redis_unavailable(exc)
            return None


def _new_redis_client() -> Any:
    return new_bounded_redis_client(
        settings.redis_url,
        budget=RedisClientBudget(
            connect_timeout_seconds=settings.cache_redis_connect_timeout_seconds,
            read_timeout_seconds=settings.cache_redis_read_timeout_seconds,
            pool_wait_timeout_seconds=settings.cache_redis_pool_wait_timeout_seconds,
            total_timeout_seconds=settings.cache_redis_total_timeout_seconds,
            max_retries=settings.cache_redis_max_retries,
        ),
    )


def new_bounded_redis_client(
    url: str,
    *,
    budget: RedisClientBudget,
    max_connections: int = 50,
    decode_responses: bool = True,
) -> Any:
    """Build a Redis client with one hard monotonic deadline per command."""
    import redis  # type: ignore
    from redis.backoff import NoBackoff  # type: ignore
    from redis.retry import Retry  # type: ignore

    command_deadline: ContextVar[float | None] = ContextVar(
        f"a_stock_redis_command_deadline_{id(budget)}",
        default=None,
    )

    class DeadlineSocket:
        """Refresh the same command deadline before every physical socket I/O."""

        def __init__(self, sock: Any, connection: Any) -> None:
            self._sock = sock
            self._connection = connection
            self._configured_timeout = connection.socket_timeout

        def _remaining(self) -> float | None:
            deadline = getattr(
                self._connection,
                "_a_stock_command_deadline",
                None,
            )
            if deadline is None:
                deadline = command_deadline.get()
            if deadline is None:
                return None
            remaining = float(deadline) - time.monotonic()
            if remaining <= 0:
                self._raise_total_timeout()
            return remaining

        def _raise_total_timeout(self) -> None:
            self._connection._a_stock_deadline_expired = True
            try:
                self._sock.shutdown(socket.SHUT_RDWR)
            except (OSError, TypeError):
                pass
            self._sock.close()
            raise redis.exceptions.TimeoutError(
                "Redis total deadline exceeded"
            )

        def _prepare_io(self) -> bool:
            remaining = self._remaining()
            timeout = self._configured_timeout
            if timeout == 0:
                self._sock.settimeout(0)
                return False
            total_limited = bool(
                remaining is not None
                and (timeout is None or remaining <= float(timeout))
            )
            if remaining is not None:
                timeout = (
                    remaining
                    if timeout is None
                    else min(float(timeout), remaining)
                )
            self._sock.settimeout(timeout)
            return total_limited

        def settimeout(self, timeout: float | None) -> None:
            self._configured_timeout = timeout
            self._prepare_io()

        def gettimeout(self) -> float | None:
            return self._configured_timeout

        def send(self, data: bytes, *args: Any, **kwargs: Any) -> int:
            total_limited = self._prepare_io()
            try:
                return self._sock.send(data, *args, **kwargs)
            except socket.timeout:
                if total_limited:
                    self._raise_total_timeout()
                raise

        def sendall(
            self,
            data: bytes,
            *args: Any,
            **kwargs: Any,
        ) -> None:
            total_limited = self._prepare_io()
            try:
                return self._sock.sendall(data, *args, **kwargs)
            except socket.timeout:
                if total_limited:
                    self._raise_total_timeout()
                raise

        def recv(self, size: int, *args: Any, **kwargs: Any) -> bytes:
            total_limited = self._prepare_io()
            try:
                return self._sock.recv(size, *args, **kwargs)
            except socket.timeout:
                if total_limited:
                    self._raise_total_timeout()
                raise

        def recv_into(
            self,
            buffer: Any,
            *args: Any,
            **kwargs: Any,
        ) -> int:
            total_limited = self._prepare_io()
            try:
                return self._sock.recv_into(buffer, *args, **kwargs)
            except socket.timeout:
                if total_limited:
                    self._raise_total_timeout()
                raise

        def __getattr__(self, name: str) -> Any:
            return getattr(self._sock, name)

    scheme = urlsplit(url).scheme.lower()
    if scheme == "rediss":
        base_connection_class = redis.SSLConnection
    elif scheme == "unix":
        base_connection_class = redis.UnixDomainSocketConnection
    else:
        base_connection_class = redis.Connection

    class TotalDeadlineConnection(base_connection_class):
        """Redis connection whose connect, handshake, write and read share a deadline."""

        def __init__(
            self,
            *args: Any,
            command_total_timeout_seconds: float,
            **kwargs: Any,
        ) -> None:
            self._a_stock_total_timeout_seconds = float(
                command_total_timeout_seconds
            )
            self._a_stock_command_deadline: float | None = None
            self._a_stock_deadline_expired = False
            self._a_stock_deadline_token: Token[float | None] | None = None
            super().__init__(*args, **kwargs)

        def _connect(self) -> Any:
            deadline = self._a_stock_command_deadline
            if deadline is None:
                deadline = command_deadline.get()
            remaining = (
                self._a_stock_total_timeout_seconds
                if deadline is None
                else float(deadline) - time.monotonic()
            )
            if remaining <= 0:
                self._a_stock_deadline_expired = True
                raise redis.exceptions.TimeoutError(
                    "Redis total deadline exceeded"
                )

            original_connect_timeout = self.socket_connect_timeout
            original_read_timeout = self.socket_timeout
            self.socket_connect_timeout = min(
                float(original_connect_timeout),
                remaining,
            )
            self.socket_timeout = min(
                float(original_read_timeout),
                remaining,
            )
            try:
                sock = super()._connect()
            finally:
                self.socket_connect_timeout = original_connect_timeout
                self.socket_timeout = original_read_timeout

            if deadline is not None and time.monotonic() >= float(deadline):
                self._a_stock_deadline_expired = True
                try:
                    sock.shutdown(2)
                except (OSError, TypeError):
                    pass
                sock.close()
                raise redis.exceptions.TimeoutError(
                    "Redis total deadline exceeded"
                )
            return DeadlineSocket(sock, self)

    class TotalDeadlineBlockingConnectionPool(redis.BlockingConnectionPool):
        """Start the command deadline before pool wait and own its cleanup."""

        operation_total_timeout_seconds = float(budget.total_timeout_seconds)
        operation_read_timeout_seconds = float(budget.read_timeout_seconds)

        def get_connection(self, command_name: str | None = None, *keys: Any, **options: Any) -> Any:
            deadline = time.monotonic() + self.operation_total_timeout_seconds
            token = command_deadline.set(deadline)
            try:
                connection = (
                    super().get_connection(command_name, *keys, **options)
                    if command_name is not None or keys or options
                    else super().get_connection()
                )
            except BaseException:
                command_deadline.reset(token)
                raise

            connection._a_stock_command_deadline = deadline
            connection._a_stock_deadline_token = token
            connection._a_stock_deadline_expired = False
            if time.monotonic() >= deadline:
                connection._a_stock_deadline_expired = True
                connection.disconnect()
                self.release(connection)
                raise redis.exceptions.TimeoutError(
                    "Redis total deadline exceeded"
                )
            return connection

        def release(self, connection: Any) -> None:
            deadline = getattr(connection, "_a_stock_command_deadline", None)
            token = getattr(connection, "_a_stock_deadline_token", None)
            expired = bool(
                getattr(connection, "_a_stock_deadline_expired", False)
            )
            if deadline is not None and time.monotonic() >= float(deadline):
                expired = True
            if expired:
                connection.disconnect()
            try:
                super().release(connection)
            finally:
                connection._a_stock_command_deadline = None
                connection._a_stock_deadline_token = None
                connection._a_stock_deadline_expired = False
                if (
                    token is not None
                    and command_deadline.get() == deadline
                ):
                    command_deadline.reset(token)

    retry = Retry(NoBackoff(), int(budget.max_retries))
    pool = TotalDeadlineBlockingConnectionPool.from_url(
        url,
        max_connections=max(1, int(max_connections)),
        timeout=min(
            float(budget.pool_wait_timeout_seconds),
            float(budget.total_timeout_seconds),
        ),
        connection_class=TotalDeadlineConnection,
        command_total_timeout_seconds=float(budget.total_timeout_seconds),
        socket_connect_timeout=float(budget.connect_timeout_seconds),
        socket_timeout=float(budget.read_timeout_seconds),
        retry=retry,
        retry_on_timeout=False,
        health_check_interval=0,
        decode_responses=bool(decode_responses),
    )
    client = redis.Redis(connection_pool=pool)
    # Keep the governing total visible on the concrete client for diagnostics.
    client._a_stock_total_timeout_seconds = float(budget.total_timeout_seconds)
    return client


def _mark_redis_unavailable(exc: Exception) -> None:
    global _REDIS_CLIENT, _REDIS_LAST_ERROR, _REDIS_UNAVAILABLE_UNTIL
    logger.warning("cache Redis unavailable: %s", exc, exc_info=True)
    _REDIS_CLIENT = _REDIS_UNAVAILABLE
    _REDIS_LAST_ERROR = "redis unavailable"
    _REDIS_UNAVAILABLE_UNTIL = time.monotonic() + REDIS_CIRCUIT_BREAKER_SECONDS
