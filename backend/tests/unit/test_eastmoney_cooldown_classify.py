"""EM-COOLDOWN-CLASSIFY(2026-07-15·回炉终态):东财错误分类治本——真风控(403/passportWeb)
不 retry 立即 cooldown+escalate 45→90→180(provider 级 streak·Redis 计);断连/空响应=瞬态桶
(回炉裁定:走 retry 链·耗尽才 cooldown reason=connection_dropped·定值 45·不 escalate);
timeout/5xx/DNS/重置=瞬态。无真库无网。"""
from __future__ import annotations

import pytest

import src.infrastructure.provider_guard as pg
import src.services.providers.eastmoney_client_service as ecs
from src.infrastructure.http_client import HttpClientError

pytestmark = pytest.mark.unit


def _wire(monkeypatch, get_bytes_fn):
    """公共桩:免真节流 sleep/免 Redis;捕 cooldown/escalate 调用与 HTTP 次数。"""
    calls = {"http": 0, "cooldown": [], "sleep": [], "escalate": 0}

    def counted(self, url, **kw):
        calls["http"] += 1
        return get_bytes_fn(calls["http"])

    def fake_escalate(provider, **kw):
        calls["escalate"] += 1
        return 45  # 升级链单独测

    monkeypatch.setattr(ecs, "_em_throttle", lambda: None)
    monkeypatch.setattr(ecs, "raise_if_provider_cooling", lambda *a: None)
    monkeypatch.setattr(ecs.time, "sleep", lambda s: calls["sleep"].append(s))
    monkeypatch.setattr(ecs, "get_shared_http_client", lambda: type("C", (), {"get_bytes": counted})())
    monkeypatch.setattr(
        ecs, "set_provider_cooldown",
        lambda provider, scope, *, ttl_seconds, reason=None, **kw: calls["cooldown"].append((scope, ttl_seconds, reason)),
    )
    monkeypatch.setattr(ecs, "escalate_cooldown_ttl", fake_escalate)
    return calls


# ─────────────── ① 风控信号:不 retry + 立即 cooldown ───────────────
def test_http_403_no_retry_immediate_cooldown(monkeypatch):
    def raise_403(n):
        raise HttpClientError("HTTP 403", status_code=403, body="forbidden")

    calls = _wire(monkeypatch, raise_403)
    with pytest.raises(RuntimeError, match="risk_control: HTTP 403"):
        ecs.eastmoney_get_json("http://x", retries=2)
    assert calls["http"] == 1  # ★不 retry(修前 3 次)
    assert not calls["sleep"]  # 无退避等待
    assert calls["cooldown"] == [("json", 45, "risk_control: HTTP 403")]
    assert calls["escalate"] == 1  # 真风控走连击升级链


def test_passportweb_in_error_body_is_risk(monkeypatch):
    def raise_502_with_marker(n):
        raise HttpClientError("HTTP 502", status_code=502, body="<a href='https://passportWeb.eastmoney.com'>")

    calls = _wire(monkeypatch, raise_502_with_marker)
    with pytest.raises(RuntimeError, match="passportWeb"):
        ecs.eastmoney_get_json("http://x", retries=2)
    assert calls["http"] == 1  # 状态码瞬态但 body 带风控标记 → 按风控处理


def test_passportweb_redirect_page_200_is_risk(monkeypatch):
    calls = _wire(monkeypatch, lambda n: b"<html>window.location='https://passportWeb.eastmoney.com/login'</html>")
    with pytest.raises(RuntimeError, match="passportWeb"):
        ecs.eastmoney_get_json("http://x", retries=2)
    assert calls["http"] == 1 and calls["cooldown"][0][0] == "json"


def test_empty_response_retries_then_connection_dropped(monkeypatch):
    # 回炉裁定:空响应归瞬态桶——retry 耗尽才 cooldown·reason=connection_dropped·不 escalate
    calls = _wire(monkeypatch, lambda n: b"")
    with pytest.raises(RuntimeError, match="empty response from server"):
        ecs.eastmoney_get_json("http://x", retries=2)
    assert calls["http"] == 3 and calls["sleep"] == [0.4, 0.8]  # 仍走 retry 链
    assert calls["cooldown"] == [("json", ecs.EASTMONEY_TRANSIENT_COOLDOWN_SECONDS, "connection_dropped")]
    assert calls["escalate"] == 0  # 定值 45·不走升级链


@pytest.mark.parametrize("disconnect", [
    HttpClientError("Server disconnected without sending a response."),  # httpx RemoteProtocolError 包装形
    HttpClientError("Remote end closed connection without response"),  # urllib RemoteDisconnected 包装形
    OSError("Empty reply from server"),  # curl 52 同义形(防漏)
], ids=["httpx_disconnect", "urllib_disconnect", "curl52_empty_reply"])
def test_server_disconnect_retries_then_connection_dropped(monkeypatch, disconnect):
    # 回炉裁定:断连归瞬态桶(可能是负载/网络非风控)——retry 耗尽才 cooldown·分类 reason 留痕
    def raise_disconnect(n):
        raise disconnect

    calls = _wire(monkeypatch, raise_disconnect)
    with pytest.raises(RuntimeError):
        ecs.eastmoney_get_json("http://x", retries=2)
    assert calls["http"] == 3 and calls["sleep"] == [0.4, 0.8]  # 仍 3 尝试 + 退避
    assert calls["cooldown"] == [("json", 45, "connection_dropped")]  # 耗尽后定值 45·非 risk_control
    assert calls["escalate"] == 0  # 不走升级链


def test_bytes_403_no_retry_and_pdf_not_sniffed_as_risk(monkeypatch):
    def raise_403(n):
        raise HttpClientError("HTTP 403", status_code=403)

    calls = _wire(monkeypatch, raise_403)
    with pytest.raises(RuntimeError, match="risk_control: HTTP 403"):
        ecs.eastmoney_get_bytes("http://x", retries=2)
    assert calls["http"] == 1 and calls["cooldown"][0][0] == "bytes"

    # 正常二进制(PDF)不被嗅成风控(marker 只嗅前段·且不在)
    calls2 = _wire(monkeypatch, lambda n: b"%PDF-1.7 " + b"\x00" * 100)
    assert ecs.eastmoney_get_bytes("http://x").startswith(b"%PDF")
    assert not calls2["cooldown"]


# ─────────────── ② 瞬态:保留 retry(0.4×n 退避)+ 定值 45 cooldown ───────────────
@pytest.mark.parametrize("transient", [
    HttpClientError("The read operation timed out"),  # 真 timeout
    HttpClientError("HTTP 503", status_code=503, body="service unavailable"),
    OSError("Connection reset by peer"),  # RST 重置≠主动断连·仍瞬态(增补②口径)
    HttpClientError("[Errno 8] nodename nor servname provided, or not known"),  # DNS 短重试
], ids=["timeout", "http503", "conn_reset", "dns_errno8"])
def test_transient_errors_still_retry_with_backoff(monkeypatch, transient):
    def always_fail(n):
        raise transient

    calls = _wire(monkeypatch, always_fail)
    with pytest.raises(RuntimeError):
        ecs.eastmoney_get_json("http://x", retries=2)
    assert calls["http"] == 3  # retries=2 → 3 次尝试(现行为保留)
    assert calls["sleep"] == [0.4, 0.8]  # 0.4×n 退避
    assert calls["cooldown"] == [("json", ecs.EASTMONEY_TRANSIENT_COOLDOWN_SECONDS, str(transient))]


def test_transient_then_success_recovers(monkeypatch):
    calls = _wire(monkeypatch, lambda n: b'{"ok":1}' if n >= 2 else (_ for _ in ()).throw(HttpClientError("HTTP 500", status_code=500)))
    assert ecs.eastmoney_get_json("http://x", retries=2) == {"ok": 1}
    assert calls["http"] == 2 and not calls["cooldown"]  # 重试救回·不冷却


# ─────────────── ③ 连击 ttl 升级:45→90→180 封顶(provider 级·Redis streak) ───────────────
def test_escalate_cooldown_ttl_doubles_and_caps(monkeypatch):
    class FakeRedis:
        def __init__(self):
            self.store: dict = {}
            self.ttls: dict = {}

        def incr(self, key):
            self.store[key] = int(self.store.get(key, 0)) + 1
            return self.store[key]

        def expire(self, key, ttl):
            self.ttls[key] = ttl

    fake = FakeRedis()
    monkeypatch.setattr(pg, "_redis_client", lambda: fake)
    ttls = [
        pg.escalate_cooldown_ttl("eastmoney", base_ttl_seconds=45, max_ttl_seconds=180)
        for _ in range(4)
    ]
    assert ttls == [45, 90, 180, 180]  # 指数递增·180 封顶不再涨
    (key,) = fake.store
    assert "eastmoney" in key and fake.ttls[key] == 900  # provider 级 streak·15min 滑窗


def test_escalate_falls_back_to_base_without_redis(monkeypatch):
    monkeypatch.setattr(pg, "_redis_client", lambda: None)
    assert pg.escalate_cooldown_ttl("eastmoney", base_ttl_seconds=45, max_ttl_seconds=180) == 45


def test_risk_cooldown_ttl_comes_from_escalator(monkeypatch):
    calls = _wire(monkeypatch, lambda n: (_ for _ in ()).throw(HttpClientError("HTTP 403", status_code=403)))
    monkeypatch.setattr(ecs, "escalate_cooldown_ttl", lambda provider, **kw: 90)  # 连击第 2 次
    with pytest.raises(RuntimeError):
        ecs.eastmoney_get_json("http://x")
    assert calls["cooldown"] == [("json", 90, "risk_control: HTTP 403")]  # ttl 透传升级值


# ─────────────── ④ 快失败 + 节流不动(派工③钉) ───────────────
def test_cooling_fast_fail_prevents_http_call(monkeypatch):
    calls = {"http": 0}
    monkeypatch.setattr(ecs, "_em_throttle", lambda: None)
    monkeypatch.setattr(
        ecs, "raise_if_provider_cooling",
        lambda *a: (_ for _ in ()).throw(pg.ProviderCooldownActive("eastmoney/json cooldown active")),
    )
    monkeypatch.setattr(ecs, "get_shared_http_client", lambda: type("C", (), {"get_bytes": lambda self, u, **k: calls.__setitem__("http", calls["http"] + 1) or b"{}"})())
    with pytest.raises(pg.ProviderCooldownActive):
        ecs.eastmoney_get_json("http://x")
    assert calls["http"] == 0  # 冷却期零外呼(raise_if_provider_cooling 快失败保留)
