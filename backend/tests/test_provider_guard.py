from __future__ import annotations

import time

from src.infrastructure import provider_guard


class _FakePipeline:
    def __init__(self, redis: "_FakeRedis") -> None:
        self.redis = redis
        self.calls: list[tuple[str, tuple, dict]] = []

    def lpush(self, *args, **kwargs):
        self.calls.append(("lpush", args, kwargs))
        return self

    def ltrim(self, *args, **kwargs):
        self.calls.append(("ltrim", args, kwargs))
        return self

    def expire(self, *args, **kwargs):
        self.calls.append(("expire", args, kwargs))
        return self

    def hincrby(self, *args, **kwargs):
        self.calls.append(("hincrby", args, kwargs))
        return self

    def hset(self, *args, **kwargs):
        self.calls.append(("hset", args, kwargs))
        return self

    def execute(self):
        return [1 for _ in self.calls]


class _FakeRedis:
    def __init__(self) -> None:
        self.values: dict[str, str] = {}
        self.expiry: dict[str, float] = {}

    def set(self, key, value, nx=False, ex=None):
        if nx and self.get(key) is not None:
            return False
        self.values[key] = value
        if ex:
            self.expiry[key] = time.time() + int(ex)
        return True

    def setex(self, key, ttl, value):
        self.values[key] = value
        self.expiry[key] = time.time() + int(ttl)
        return True

    def get(self, key):
        expires_at = self.expiry.get(key)
        if expires_at is not None and expires_at <= time.time():
            self.values.pop(key, None)
            self.expiry.pop(key, None)
            return None
        return self.values.get(key)

    def ttl(self, key):
        if self.get(key) is None:
            return -2
        expires_at = self.expiry.get(key)
        if expires_at is None:
            return -1
        return max(1, int(expires_at - time.time()))

    def eval(self, _script, _numkeys, key, owner):
        if self.get(key) == owner:
            self.values.pop(key, None)
            self.expiry.pop(key, None)
            return 1
        return 0

    def pipeline(self):
        return _FakePipeline(self)


def test_provider_lock_is_mutex_and_owner_released(monkeypatch) -> None:
    fake = _FakeRedis()
    monkeypatch.setattr(provider_guard, "_redis_client", lambda: fake)

    first = provider_guard.acquire_provider_lock("cninfo", "news.provider_backfill", ttl_seconds=30, owner="task:1")
    second = provider_guard.acquire_provider_lock("cninfo", "news.provider_backfill", ttl_seconds=30, owner="task:2")

    assert first.acquired is True
    assert second.acquired is False
    assert second.remaining_ttl_seconds is not None
    assert first.release() is True

    third = provider_guard.acquire_provider_lock("cninfo", "news.provider_backfill", ttl_seconds=30, owner="task:3")
    assert third.acquired is True


def test_provider_cooldown_round_trip(monkeypatch) -> None:
    fake = _FakeRedis()
    monkeypatch.setattr(provider_guard, "_redis_client", lambda: fake)

    assert provider_guard.get_provider_cooldown("eastmoney", "json") is None
    assert provider_guard.set_provider_cooldown("eastmoney", "json", ttl_seconds=30, reason="timeout") is True

    cooldown = provider_guard.get_provider_cooldown("eastmoney", "json")
    assert cooldown is not None
    assert cooldown["provider"] == "eastmoney"
    assert cooldown["scope"] == "json"
    assert cooldown["reason"] == "timeout"
    assert cooldown["remaining_ttl_seconds"] is not None
