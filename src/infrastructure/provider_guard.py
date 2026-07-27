from __future__ import annotations

import json
import os
import socket
import time
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

from src.infrastructure.cache import _redis_client, cache_key


PROVIDER_GUARD_EVENT_TTL_SECONDS = 7 * 24 * 60 * 60


class ProviderCooldownActive(RuntimeError):
    """Raised when a provider is in a short Redis cooldown window."""


class ProviderCircuitOpen(RuntimeError):
    def __init__(self, provider: str, scope: str, *, retry_after: float) -> None:
        self.provider = provider
        self.scope = scope
        self.retry_after = max(0.0, float(retry_after))
        super().__init__(f"{provider}/{scope} circuit open; retry_after={self.retry_after:.3f}s")


@dataclass(frozen=True)
class ProviderCircuitPermit:
    provider: str
    scope: str
    allowed: bool
    owner: str | None = None
    half_open: bool = False
    degraded: bool = False
    retry_after: float = 0.0


@dataclass
class ProviderLock:
    provider: str
    scope: str
    key: str
    owner: str
    ttl_seconds: int
    acquired: bool
    degraded: bool = False
    error: str | None = None
    remaining_ttl_seconds: int | None = None

    def release(self) -> bool:
        if not self.acquired or self.degraded:
            return False
        client = _redis_client()
        if not client:
            return False
        try:
            script = """
            if redis.call("get", KEYS[1]) == ARGV[1] then
                return redis.call("del", KEYS[1])
            end
            return 0
            """
            released = bool(client.eval(script, 1, self.key, self.owner))
            if released:
                record_provider_guard_event(
                    self.provider,
                    self.scope,
                    "lock_released",
                    metadata={"owner": self.owner},
                )
            return released
        except Exception:  # noqa: BLE001 - lock release is best-effort
            return False


def acquire_provider_lock(
    provider: str,
    scope: str,
    *,
    ttl_seconds: int,
    owner: str | None = None,
) -> ProviderLock:
    provider_name = _clean_part(provider)
    scope_name = _clean_part(scope)
    bounded_ttl = max(1, int(ttl_seconds))
    lock_key = cache_key("provider_lock", provider_name, scope_name)
    lock_owner = owner or _default_owner()
    client = _redis_client()
    if not client:
        return ProviderLock(
            provider=provider_name,
            scope=scope_name,
            key=lock_key,
            owner=lock_owner,
            ttl_seconds=bounded_ttl,
            acquired=True,
            degraded=True,
            error="redis unavailable",
        )
    try:
        acquired = bool(client.set(lock_key, lock_owner, nx=True, ex=bounded_ttl))
        remaining = int(client.ttl(lock_key) or 0) if not acquired else bounded_ttl
        lock = ProviderLock(
            provider=provider_name,
            scope=scope_name,
            key=lock_key,
            owner=lock_owner,
            ttl_seconds=bounded_ttl,
            acquired=acquired,
            remaining_ttl_seconds=remaining,
        )
        record_provider_guard_event(
            provider_name,
            scope_name,
            "lock_acquired" if acquired else "lock_busy",
            metadata={"owner": lock_owner, "ttl_seconds": bounded_ttl, "remaining_ttl_seconds": remaining},
        )
        return lock
    except Exception as exc:  # noqa: BLE001 - provider pulls should continue if Redis is down
        return ProviderLock(
            provider=provider_name,
            scope=scope_name,
            key=lock_key,
            owner=lock_owner,
            ttl_seconds=bounded_ttl,
            acquired=True,
            degraded=True,
            error=str(exc)[:200],
        )


def set_provider_cooldown(
    provider: str,
    scope: str,
    *,
    ttl_seconds: int,
    reason: str | None = None,
    metadata: dict[str, Any] | None = None,
) -> bool:
    provider_name = _clean_part(provider)
    scope_name = _clean_part(scope)
    bounded_ttl = max(1, int(ttl_seconds))
    now = time.time()
    payload = {
        "provider": provider_name,
        "scope": scope_name,
        "reason": (reason or "")[:500],
        "metadata": metadata or {},
        "created_at": datetime.now(timezone.utc).isoformat(),
        "expires_at_epoch": now + bounded_ttl,
        "ttl_seconds": bounded_ttl,
    }
    client = _redis_client()
    if not client:
        return False
    try:
        client.setex(_cooldown_key(provider_name, scope_name), bounded_ttl, json.dumps(payload, ensure_ascii=False, default=str))
        record_provider_guard_event(provider_name, scope_name, "cooldown_set", metadata=payload)
        return True
    except Exception:  # noqa: BLE001 - cooldown is a control hint, not an authority
        return False


def acquire_provider_circuit(
    provider: str,
    scope: str,
    *,
    half_open_lock_seconds: int,
    owner: str | None = None,
) -> ProviderCircuitPermit:
    """Return one token-fenced half-open owner after an open circuit expires."""
    provider_name = _clean_part(provider)
    scope_name = _clean_part(scope)
    lock_seconds = max(1, int(half_open_lock_seconds))
    client = _redis_client()
    if not client:
        return ProviderCircuitPermit(provider_name, scope_name, allowed=True, degraded=True)
    state_key = _circuit_state_key(provider_name, scope_name)
    lock_key = _circuit_half_open_key(provider_name, scope_name)
    now = time.time()
    try:
        raw = client.get(state_key)
        if not raw:
            return ProviderCircuitPermit(provider_name, scope_name, allowed=True)
        state = json.loads(raw)
        open_until = float(state.get("open_until_epoch") or 0.0)
        if open_until > now:
            return ProviderCircuitPermit(
                provider_name,
                scope_name,
                allowed=False,
                retry_after=open_until - now,
            )
        token = owner or _default_owner()
        if client.set(lock_key, token, nx=True, ex=lock_seconds):
            return ProviderCircuitPermit(
                provider_name,
                scope_name,
                allowed=True,
                owner=token,
                half_open=True,
            )
        ttl = float(client.ttl(lock_key) or 0)
        return ProviderCircuitPermit(
            provider_name,
            scope_name,
            allowed=False,
            retry_after=max(ttl, 0.001),
        )
    except Exception:  # noqa: BLE001 - provider transport remains available if guard Redis fails
        return ProviderCircuitPermit(
            provider_name,
            scope_name,
            allowed=True,
            degraded=True,
            retry_after=0.0,
        )


def open_provider_circuit(
    permit: ProviderCircuitPermit,
    *,
    cooldown_seconds: int,
    reason: str,
) -> bool:
    """Open/re-open a circuit; a half-open transition requires its exact token."""
    client = _redis_client()
    if not client:
        return False
    ttl = max(1, int(cooldown_seconds))
    payload = json.dumps(
        {
            "provider": permit.provider,
            "scope": permit.scope,
            "reason": str(reason)[:500],
            "open_until_epoch": time.time() + ttl,
        },
        ensure_ascii=False,
    )
    state_key = _circuit_state_key(permit.provider, permit.scope)
    retention_seconds = ttl + max(60, ttl)
    try:
        if permit.half_open:
            if not permit.owner:
                return False
            script = """
            if redis.call("get", KEYS[2]) ~= ARGV[1] then
                return 0
            end
            redis.call("setex", KEYS[1], ARGV[2], ARGV[3])
            redis.call("del", KEYS[2])
            return 1
            """
            return bool(
                client.eval(
                    script,
                    2,
                    state_key,
                    _circuit_half_open_key(permit.provider, permit.scope),
                    permit.owner,
                    retention_seconds,
                    payload,
                )
            )
        client.setex(state_key, retention_seconds, payload)
        return True
    except Exception:  # noqa: BLE001 - circuit is a resilience hint
        return False


def close_provider_circuit(permit: ProviderCircuitPermit) -> bool:
    """Close only if the current caller still owns the half-open token."""
    if not permit.half_open:
        return True
    if not permit.owner:
        return False
    client = _redis_client()
    if not client:
        return False
    try:
        script = """
        if redis.call("get", KEYS[2]) ~= ARGV[1] then
            return 0
        end
        redis.call("del", KEYS[1])
        redis.call("del", KEYS[2])
        return 1
        """
        return bool(
            client.eval(
                script,
                2,
                _circuit_state_key(permit.provider, permit.scope),
                _circuit_half_open_key(permit.provider, permit.scope),
                permit.owner,
            )
        )
    except Exception:  # noqa: BLE001 - caller result remains authoritative
        return False


def escalate_cooldown_ttl(
    provider: str,
    *,
    base_ttl_seconds: int,
    max_ttl_seconds: int,
    window_seconds: int = 900,
) -> int:
    """风控连击 ttl 升级(EM-COOLDOWN-CLASSIFY 2026-07-15):同一 provider 连续风控 →
    base×2^(n-1) 指数递增封顶 max(45→90→180)——定值反复撞会 prolong 封禁。streak 按
    provider 级计(风控封 IP 不分 json/bytes scope);窗口内(默认 15min>max ttl·冷却期满
    再犯仍算连击)无新风控自然过期重置。Redis 不可用 → 回落 base(cooldown 同基座同降级)。"""
    provider_name = _clean_part(provider)
    client = _redis_client()
    if not client:
        return int(base_ttl_seconds)
    key = cache_key("provider_cooldown_streak", provider_name)
    try:
        streak = int(client.incr(key))
        client.expire(key, max(1, int(window_seconds)))
        return int(min(int(base_ttl_seconds) * (2 ** max(0, streak - 1)), int(max_ttl_seconds)))
    except Exception:  # noqa: BLE001 - escalation is a control hint, not an authority
        return int(base_ttl_seconds)


def get_provider_cooldown(provider: str, scope: str) -> dict[str, Any] | None:
    provider_name = _clean_part(provider)
    scope_name = _clean_part(scope)
    client = _redis_client()
    if not client:
        return None
    key = _cooldown_key(provider_name, scope_name)
    try:
        raw = client.get(key)
        if not raw:
            return None
        payload = json.loads(raw)
        ttl = int(client.ttl(key) or 0)
        if ttl <= 0:
            return None
        return {**payload, "remaining_ttl_seconds": ttl}
    except Exception:  # noqa: BLE001
        return None


def provider_guard_redis_available() -> bool:
    return _redis_client() is not None


def raise_if_provider_cooling(provider: str, scope: str) -> None:
    cooldown = get_provider_cooldown(provider, scope)
    if not cooldown:
        return
    reason = cooldown.get("reason") or "provider cooldown active"
    ttl = cooldown.get("remaining_ttl_seconds")
    raise ProviderCooldownActive(f"{provider}/{scope} cooldown active: {reason}; retry_after={ttl}s")


def record_provider_guard_event(
    provider: str,
    scope: str,
    event: str,
    *,
    metadata: dict[str, Any] | None = None,
) -> None:
    client = _redis_client()
    if not client:
        return
    provider_name = _clean_part(provider)
    scope_name = _clean_part(scope)
    event_key = cache_key("provider_guard_events", provider_name, scope_name)
    stats_key = cache_key("provider_guard_stats", provider_name, scope_name)
    payload = {
        "provider": provider_name,
        "scope": scope_name,
        "event": str(event),
        "metadata": metadata or {},
        "created_at": datetime.now(timezone.utc).isoformat(),
    }
    try:
        pipe = client.pipeline()
        pipe.lpush(event_key, json.dumps(payload, ensure_ascii=False, default=str))
        pipe.ltrim(event_key, 0, 99)
        pipe.expire(event_key, PROVIDER_GUARD_EVENT_TTL_SECONDS)
        pipe.hincrby(stats_key, f"{event}_count", 1)
        pipe.hset(stats_key, mapping={"last_event": str(event), "last_event_at": payload["created_at"]})
        pipe.expire(stats_key, PROVIDER_GUARD_EVENT_TTL_SECONDS)
        pipe.execute()
    except Exception:  # noqa: BLE001
        return


def _cooldown_key(provider: str, scope: str) -> str:
    return cache_key("provider_cooldown", provider, scope)


def _circuit_state_key(provider: str, scope: str) -> str:
    return cache_key("provider_circuit_state", provider, scope)


def _circuit_half_open_key(provider: str, scope: str) -> str:
    return cache_key("provider_circuit_half_open", provider, scope)


def _clean_part(value: str) -> str:
    return str(value or "unknown").strip().lower().replace(" ", "_")


def _default_owner() -> str:
    return f"{socket.gethostname()}:{os.getpid()}:{uuid.uuid4().hex}"
