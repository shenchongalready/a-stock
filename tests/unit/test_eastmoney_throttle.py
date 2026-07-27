"""Part B 东财节流 · eastmoney_get_* 前串行 + ≥EM_MIN_INTERVAL 间隔 + jitter + 线程锁。无真库。"""
from __future__ import annotations

import threading
import time as _time

import pytest

import src.services.providers.eastmoney_client_service as ecs

pytestmark = pytest.mark.unit


def test_throttle_sleeps_min_interval_back_to_back(monkeypatch):
    slept: list = []
    monkeypatch.setattr(ecs.time, "sleep", lambda s: slept.append(s))
    monkeypatch.setattr(ecs.random, "uniform", lambda a, b: 0.0)
    ecs._em_last_call[0] = ecs.time.time()  # 刚调过 → 下一调须等满间隔
    ecs._em_throttle()
    assert slept and slept[-1] >= ecs.EM_MIN_INTERVAL - 0.05  # ≥1s 间隔


def test_throttle_no_sleep_when_interval_elapsed(monkeypatch):
    slept: list = []
    monkeypatch.setattr(ecs.time, "sleep", lambda s: slept.append(s))
    ecs._em_last_call[0] = ecs.time.time() - (ecs.EM_MIN_INTERVAL + 5)  # 久未调
    ecs._em_throttle()
    assert not slept  # 间隔已过 → 不 sleep


def test_throttle_serializes_under_concurrency(monkeypatch):
    monkeypatch.setattr(ecs, "EM_MIN_INTERVAL", 0.05)
    monkeypatch.setattr(ecs.random, "uniform", lambda a, b: 0.0)
    ecs._em_last_call[0] = 0.0
    start = _time.time()
    threads = [threading.Thread(target=ecs._em_throttle) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    # 锁在 sleep 期间持有 → 4 线程串行:首调不 sleep(last=0)、后 3 调各 ≥0.05 → 总 ≥0.1(并行无锁会 ~0)。
    assert _time.time() - start >= 0.05 * 2


def test_em_min_interval_from_env(monkeypatch):
    monkeypatch.setenv("EASTMONEY_MIN_INTERVAL_SECONDS", "2.5")
    assert ecs._em_min_interval() == 2.5
    monkeypatch.setenv("EASTMONEY_MIN_INTERVAL_SECONDS", "garbage")
    assert ecs._em_min_interval() == 1.0  # 坏值回落默认


def test_eastmoney_get_json_invokes_throttle(monkeypatch):
    called: list = []
    monkeypatch.setattr(ecs, "_em_throttle", lambda: called.append("json"))
    monkeypatch.setattr(ecs, "raise_if_provider_cooling", lambda *a: None)
    monkeypatch.setattr(ecs, "get_shared_http_client", lambda: type("C", (), {"get_bytes": lambda self, u, **k: b'{"ok":1}'})())
    out = ecs.eastmoney_get_json("http://x")
    assert called == ["json"] and out == {"ok": 1}  # 每次外呼前过节流


def test_eastmoney_get_bytes_invokes_throttle(monkeypatch):
    called: list = []
    monkeypatch.setattr(ecs, "_em_throttle", lambda: called.append("bytes"))
    monkeypatch.setattr(ecs, "raise_if_provider_cooling", lambda *a: None)
    monkeypatch.setattr(ecs, "get_shared_http_client", lambda: type("C", (), {"get_bytes": lambda self, u, **k: b"raw"})())
    out = ecs.eastmoney_get_bytes("http://x")
    assert called == ["bytes"] and out == b"raw"
