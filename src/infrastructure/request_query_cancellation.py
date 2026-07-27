"""Cancel PostgreSQL work when a client leaves an explicitly heavy GET route."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from contextlib import contextmanager, suppress
from contextvars import ContextVar
from dataclasses import dataclass
from threading import Lock
from typing import Any, Iterator


logger = logging.getLogger(__name__)

Receive = Callable[[], Awaitable[dict[str, Any]]]
Send = Callable[[dict[str, Any]], Awaitable[None]]
ASGIApp = Callable[[dict[str, Any], Receive, Send], Awaitable[None]]

HEAVY_GET_PATHS = frozenset(
    {
        "/admin/data-sync/backfill-plan",
        "/admin/timescale/reconciliation",
        "/admin/timescale/diff",
        "/admin/timescale/replay-plan",
        "/admin/timescale/market-signals/quality",
        "/admin/news/governance-audit",
        "/analytics/portfolio/attribution",
        "/news/search",
    }
)
_FACTOR_HISTORY_PREFIX = "/analytics/stocks/"
_FACTOR_HISTORY_SUFFIX = "/factor-history-summary"


class ClientDisconnected(RuntimeError):
    """Prevent a disconnected request from opening more database work."""


@dataclass
class _ConnectionRegistration:
    registry: "RequestQueryCancellation"
    key: int
    closed: bool = False

    def close(self) -> None:
        if not self.closed:
            self.closed = True
            self.registry.unregister(self.key)

    def ensure_connected(self) -> None:
        self.registry.ensure_connected()


class RequestQueryCancellation:
    """Thread-safe registry shared by the ASGI task and sync route threads."""

    def __init__(self) -> None:
        self._lock = Lock()
        self._connections: dict[int, Any] = {}
        self._disconnected = False

    def register(self, driver_connection: Any) -> _ConnectionRegistration:
        key = id(driver_connection)
        with self._lock:
            if self._disconnected:
                raise ClientDisconnected("client disconnected before database work started")
            self._connections[key] = driver_connection
        return _ConnectionRegistration(self, key)

    def unregister(self, key: int) -> None:
        with self._lock:
            self._connections.pop(int(key), None)

    def ensure_connected(self) -> None:
        with self._lock:
            if self._disconnected:
                raise ClientDisconnected("client disconnected before transaction commit")

    def cancel_all(self) -> int:
        with self._lock:
            self._disconnected = True
            connections = list(self._connections.values())
        cancelled = 0
        for connection in connections:
            try:
                connection.cancel()
                cancelled += 1
            except Exception:  # noqa: BLE001 - disconnect cancellation is best-effort
                logger.warning("client disconnect database cancel failed", exc_info=True)
        return cancelled


_request_query_cancellation: ContextVar[RequestQueryCancellation | None] = ContextVar(
    "request_query_cancellation",
    default=None,
)


@contextmanager
def request_query_cancellation_context(registry: RequestQueryCancellation) -> Iterator[None]:
    token = _request_query_cancellation.set(registry)
    try:
        yield
    finally:
        _request_query_cancellation.reset(token)


def register_session_for_disconnect(session: Any) -> _ConnectionRegistration | None:
    registry = _request_query_cancellation.get()
    if registry is None:
        return None
    sqlalchemy_connection = session.connection()
    pool_proxy = sqlalchemy_connection.connection
    driver_connection = getattr(pool_proxy, "driver_connection", pool_proxy)
    return registry.register(driver_connection)


class DisconnectQueryCancelMiddleware:
    """Observe ``http.disconnect`` and cancel DB connections for heavy GETs."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: dict[str, Any], receive: Receive, send: Send) -> None:
        if not is_cancellable_heavy_get(scope):
            await self.app(scope, receive, send)
            return

        registry = RequestQueryCancellation()
        messages: asyncio.Queue[dict[str, Any]] = asyncio.Queue()

        async def pump_receive() -> None:
            while True:
                message = await receive()
                await messages.put(message)
                if message.get("type") == "http.disconnect":
                    cancelled = await asyncio.to_thread(registry.cancel_all)
                    logger.info(
                        "client disconnected from heavy GET path=%s cancelled_connections=%s",
                        scope.get("path"),
                        cancelled,
                    )
                    return

        async def buffered_receive() -> dict[str, Any]:
            return await messages.get()

        with request_query_cancellation_context(registry):
            watcher = asyncio.create_task(pump_receive())
            try:
                await self.app(scope, buffered_receive, send)
            finally:
                watcher.cancel()
                with suppress(asyncio.CancelledError):
                    await watcher


def is_cancellable_heavy_get(scope: dict[str, Any]) -> bool:
    if scope.get("type") != "http" or str(scope.get("method") or "").upper() != "GET":
        return False
    path = str(scope.get("path") or "")
    if path in HEAVY_GET_PATHS:
        return True
    if not (path.startswith(_FACTOR_HISTORY_PREFIX) and path.endswith(_FACTOR_HISTORY_SUFFIX)):
        return False
    ts_code = path[len(_FACTOR_HISTORY_PREFIX) : -len(_FACTOR_HISTORY_SUFFIX)]
    return bool(ts_code and "/" not in ts_code)


__all__ = [
    "ClientDisconnected",
    "DisconnectQueryCancelMiddleware",
    "HEAVY_GET_PATHS",
    "RequestQueryCancellation",
    "is_cancellable_heavy_get",
    "register_session_for_disconnect",
    "request_query_cancellation_context",
]
