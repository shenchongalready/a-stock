from __future__ import annotations

import json

from src.infrastructure import cache


class _FakeRedis:
    def __init__(self, *, fail_get: bool = False) -> None:
        self.fail_get = fail_get
        self.values: dict[str, str] = {}
        self.commands: list[str] = []

    def ping(self) -> bool:
        return True

    def get(self, key: str):
        self.commands.append("get")
        if self.fail_get:
            raise ConnectionError("redis read failed")
        return self.values.get(key)

    def setex(self, key: str, ttl: int, value: str) -> None:
        self.commands.append("setex")
        self.values[key] = value

    def hgetall(self, key: str) -> dict:
        return {}

    def pipeline(self):
        self.commands.append("pipeline")
        return self

    def hincrby(self, *args, **kwargs):
        return self

    def hset(self, *args, **kwargs):
        return self

    def expire(self, *args, **kwargs):
        return self

    def execute(self):
        self.commands.append("execute")
        return []

    def eval(self, script: str, numkeys: int, key: str, stats_key: str, ttl_seconds: int):
        self.commands.append("eval")
        return self.values.get(key)


def _reset_cache_state(monkeypatch, now: float = 100.0) -> None:
    monkeypatch.setattr(cache, "_REDIS_CLIENT", None)
    monkeypatch.setattr(cache, "_REDIS_UNAVAILABLE_UNTIL", 0.0)
    monkeypatch.setattr(cache, "_REDIS_LAST_ERROR", None)
    monkeypatch.setattr(cache, "REDIS_CIRCUIT_BREAKER_SECONDS", 10)
    monkeypatch.setattr(cache.time, "monotonic", lambda: now)


def test_redis_client_retries_after_circuit_breaker_ttl(monkeypatch) -> None:
    _reset_cache_state(monkeypatch, now=100.0)
    attempts = {"count": 0}
    healthy = _FakeRedis()

    def fake_connect():
        attempts["count"] += 1
        if attempts["count"] == 1:
            raise ConnectionError("redis boot failed")
        return healthy

    monkeypatch.setattr(cache, "_new_redis_client", fake_connect)

    assert cache._redis_client() is None
    assert attempts["count"] == 1
    assert cache._redis_client() is None
    assert attempts["count"] == 1

    monkeypatch.setattr(cache.time, "monotonic", lambda: 111.0)
    assert cache._redis_client() is healthy
    assert attempts["count"] == 2


def test_redis_operation_failure_opens_circuit_and_recovers(monkeypatch) -> None:
    _reset_cache_state(monkeypatch, now=200.0)
    bad = _FakeRedis(fail_get=True)
    good = _FakeRedis()
    attempts = iter([bad, good])
    monkeypatch.setattr(cache, "_new_redis_client", lambda: next(attempts))

    first = cache.get_json("k")
    assert first.hit is False
    assert first.error == "redis unavailable"

    assert cache._redis_client() is None
    monkeypatch.setattr(cache.time, "monotonic", lambda: 211.0)
    assert cache._redis_client() is good


def test_get_or_set_hit_records_stats_in_single_redis_roundtrip(monkeypatch) -> None:
    _reset_cache_state(monkeypatch, now=300.0)
    fake = _FakeRedis()
    key = cache.cache_key("unit", "hit")
    fake.values[key] = json.dumps({"value": 7})
    monkeypatch.setattr(cache, "_new_redis_client", lambda: fake)

    result = cache.get_or_set_json(
        key,
        lambda: {"value": 0},
        ttl_seconds=60,
    )

    assert result["value"] == 7
    assert result["redis_cache"]["hit"] is True
    assert fake.commands == ["eval"]
