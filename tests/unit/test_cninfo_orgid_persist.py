"""ORGID-PERSIST(2026-07-15):巨潮 orgId 持久化——批量表(szse_stock.json 统一表)每日
随 sync_stock_basic 刷新 + 读路径库优先 + 在线 resolver write-through 兜底。
★不透明红线:响应里的证券代码/名称不反写本地(430047→920047 实证);
★判变=内容 sha256 非 ETag。无真库无网(HTTP/库/cache 全桩)。"""
from __future__ import annotations

import json

import pytest

import src.services.providers.cninfo_client_service as client
import src.services.providers.cninfo_org_id_service as svc

pytestmark = pytest.mark.unit

_BULK_ROWS = [
    {"category": "A股", "code": "601318", "orgId": "9900002221", "pinyin": "zgpa", "zwjc": "中国平安"},
    {"category": "A股", "code": "000001", "orgId": "gssz0000001", "pinyin": "payh", "zwjc": "平安银行"},
    {"category": "A股", "code": "920002", "orgId": "gfbj0873843", "pinyin": "wlgf", "zwjc": "万林股份"},
    {"category": "A股", "code": "999999", "orgId": "gs9999999", "pinyin": "x", "zwjc": "本地无此码"},
    {"category": "A股", "code": "600000", "orgId": "gssh0600000", "pinyin": "pfyh", "zwjc": "浦发银行X"},  # 名差异审计
]
_LOCAL = [
    {"ts_code": "601318.SH", "symbol": "601318", "name": "中国平安"},
    {"ts_code": "000001.SZ", "symbol": "000001", "name": "平安银行"},
    {"ts_code": "920002.BJ", "symbol": "920002", "name": "万林股份"},
    {"ts_code": "600000.SH", "symbol": "600000", "name": "浦发银行"},
]


class _CacheRead:
    def __init__(self, hit, value=None):
        self.hit, self.value, self.error = hit, value, None


def _wire_bulk(monkeypatch, *, raw=None, cached_hash=None):
    calls = {"execute": [], "cache_set": [], "http": 0}

    def fake_fetch_raw():
        calls["http"] += 1
        return raw if raw is not None else json.dumps({"stockList": _BULK_ROWS}).encode("utf-8")

    monkeypatch.setattr(svc, "_fetch_szse_stock_raw", fake_fetch_raw)
    monkeypatch.setattr(svc, "fetch_all", lambda sql, params: list(_LOCAL))
    monkeypatch.setattr(svc, "execute", lambda sql, params: calls["execute"].append((sql, params)) or len(json.loads(params["pairs"])))
    monkeypatch.setattr(svc, "cache_get_json", lambda key: _CacheRead(cached_hash is not None, cached_hash))
    monkeypatch.setattr(svc, "cache_set_json", lambda key, value, *, ttl_seconds: calls["cache_set"].append(value) or True)
    return calls


# ─────────────── 批量刷新:JOIN 映射/幂等/hash 跳过/不透明 ───────────────
def test_bulk_join_maps_six_digit_code_to_canonical_ts_code(monkeypatch):
    calls = _wire_bulk(monkeypatch)
    out = svc.refresh_org_ids_from_bulk()
    assert out["skipped"] is False and out["source_rows"] == 5 and out["matched"] == 4
    sql, params = calls["execute"][0]
    pairs = {p["ts_code"]: p["org_id"] for p in json.loads(params["pairs"])}
    assert pairs["601318.SH"] == "9900002221"  # SH
    assert pairs["000001.SZ"] == "gssz0000001"  # SZ
    assert pairs["920002.BJ"] == "gfbj0873843"  # BJ(北交所同覆盖·探针 327/327)
    assert "999999" not in str(pairs)  # 本地无此码 → 不建行不入对
    assert "status = 'L'" in sql  # 只碰 L 态
    assert out["name_diffs_logged"] == 1  # 600000 zwjc 差异:审计不阻断


def test_bulk_update_is_idempotent_and_never_writes_code_or_name(monkeypatch):
    calls = _wire_bulk(monkeypatch)
    svc.refresh_org_ids_from_bulk(force=True)
    svc.refresh_org_ids_from_bulk(force=True)
    assert len(calls["execute"]) == 2 and calls["execute"][0] == calls["execute"][1]  # 重跑同参=幂等 UPDATE
    sql, params = calls["execute"][0]
    assert "SET org_id" in sql and "name" not in sql.split("SET")[1].split("FROM")[0]  # ★只写 org_id
    assert all(set(p) == {"ts_code", "org_id"} for p in json.loads(params["pairs"]))  # ★不携响应代码/名称


def test_bulk_skips_when_content_hash_unchanged(monkeypatch):
    import hashlib

    raw = json.dumps({"stockList": _BULK_ROWS}).encode("utf-8")
    calls = _wire_bulk(monkeypatch, raw=raw, cached_hash=hashlib.sha256(raw).hexdigest())
    out = svc.refresh_org_ids_from_bulk()
    assert out["skipped"] is True and out["reason"] == "content_hash_unchanged"
    assert not calls["execute"] and not calls["cache_set"]  # 零写(★判变=内容 hash 非 ETag)


def test_bulk_unexpected_shape_raises(monkeypatch):
    _wire_bulk(monkeypatch, raw=b'{"unexpected": true}')
    with pytest.raises(RuntimeError, match="unexpected shape"):
        svc.refresh_org_ids_from_bulk()  # 上抛给 sync_stock_basic 侧 best-effort 包


# ─────────────── 读路径:库优先/write-through ───────────────
def _wire_resolve(monkeypatch, *, persisted, announcements=None):
    client.resolve_cninfo_stock.cache_clear()
    calls = {"post": 0, "write_through": []}
    monkeypatch.setattr(client, "resolve_stock_metadata", lambda value: None)  # 库读桩(B1)
    monkeypatch.setattr(client, "get_stock_org_id", lambda ts: persisted)
    monkeypatch.setattr(client, "write_through_org_id", lambda ts, org: calls["write_through"].append((ts, org)))

    def fake_post(payload):
        calls["post"] += 1
        return {"announcements": announcements or []}

    monkeypatch.setattr(client, "_post_cninfo", fake_post)
    return calls


def test_resolve_prefers_persisted_org_id_zero_http(monkeypatch):
    calls = _wire_resolve(monkeypatch, persisted="9900002221")
    out = client.resolve_cninfo_stock("601318.SH")
    assert out == {"ts_code": "601318.SH", "sec_code": "601318", "org_id": "9900002221", "stock_param": "601318,9900002221"}
    assert calls["post"] == 0  # 库命中零外呼(批量回填后逐股在线 resolve 净降)


def test_resolve_missing_falls_to_online_and_writes_through(monkeypatch):
    calls = _wire_resolve(
        monkeypatch,
        persisted=None,
        announcements=[{"secCode": "601318", "secName": "中国平安", "orgId": "9900002221"}],
    )
    out = client.resolve_cninfo_stock("601318.SH")
    assert out["org_id"] == "9900002221" and calls["post"] == 1
    assert calls["write_through"] == [("601318.SH", "9900002221")]  # 回库供下次直读


def test_resolve_online_new_code_row_not_matched_not_written(monkeypatch):
    # ★不透明红线(430047→920047 实况):响应行是新代码 → 不匹配本地 code → 不取用不回写
    calls = _wire_resolve(
        monkeypatch,
        persisted=None,
        announcements=[{"secCode": "920047", "secName": "新码行", "orgId": "9900006121"}],
    )
    out = client.resolve_cninfo_stock("430047.BJ")
    assert out["org_id"] is None  # 老码查不到 orgId=诚实缺失(fallback stock_param)
    assert not calls["write_through"]
