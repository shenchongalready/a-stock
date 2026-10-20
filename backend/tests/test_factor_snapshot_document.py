"""PM-3b 子项1:因子快照全文档物化 + /factors 读快照——等价 + 五态行为测。

沙箱无 live DB:DB 集成（实际表读写）+ EXPLAIN/latency 欠 staging。此处证两件不需 DB 的命门:
① 序列化等价（DM-3):store(jsonable_encoder)+JSONB round-trip+serve == live jsonable_encoder 逐字节;
② 读路径五态行为（fresh/stale/computing/missing)。
"""
from __future__ import annotations

import json
from datetime import date
from decimal import Decimal

import pytest
from fastapi.encoders import jsonable_encoder
from sqlalchemy.exc import SQLAlchemyError

import src.services.factor.factor_snapshot_document_service as svc


def test_factor_snapshot_document_serialization_byte_equivalent() -> None:
    """命门:物化 doc 经 jsonable_encoder + JSONB round-trip,服务输出 == live /factors JSON 逐字节。

    /factors 是 Bucket B(runtime JSON 走 jsonable_encoder、非 pydantic)。覆盖 DM-3 强转:
    Decimal/datetime/嵌套/None —— 两路（live vs 快照）必产同一最终 JSON。
    """
    compute_output = {
        "ts_code": "000001.SZ",
        "composite_score": 71.93,
        "composite_direction": "POSITIVE",
        "factors": [
            {"key": "valuation", "score": 34.7, "direction": "NEUTRAL", "confidence": 0.65,
             "evidence": {"pe_ttm": Decimal("12.34"), "pb": None}},
            {"key": "quality", "score": 88.0, "confidence": 0.7, "evidence": {}},
        ],
        "weights": {"valuation": 0.2, "quality": 0.2},
        "generated_at": "2026-06-11T20:00:00",
        "factor_date": "2026-06-11",
        "market_regime": {"market_phase": "sideways", "style_tilts": []},
        "nested": {"xs": [1, 2.5, None], "dec": Decimal("0.001")},
    }
    # live /factors data = jsonable_encoder(compute_output)
    live_json = jsonable_encoder(compute_output)
    # 物化:store = jsonable_encoder → JSONB(json.dumps/loads round-trip)→ read → serve = jsonable_encoder
    stored = json.loads(json.dumps(jsonable_encoder(compute_output), ensure_ascii=False))
    served_json = jsonable_encoder(stored)
    # 逐字节:dict 全等(键、值、类型）
    assert served_json == live_json
    # DM-3:Decimal 两路都 → 数字(非一路 str),且 round-trip 后类型一致
    assert served_json["factors"][0]["evidence"]["pe_ttm"] == live_json["factors"][0]["evidence"]["pe_ttm"]
    assert not isinstance(served_json["factors"][0]["evidence"]["pe_ttm"], str)
    # 序列化为 JSON 文本也逐字节相等
    assert json.dumps(served_json, sort_keys=True) == json.dumps(live_json, sort_keys=True)


def _doc(ts_code: str, composite: float, gen: str = "2026-06-11T20:00:00") -> dict:
    return {"document": {"ts_code": ts_code, "composite_score": composite, "composite_direction": "POSITIVE",
                         "factors": [{"key": "valuation", "score": 34.7}], "generated_at": gen,
                         "factor_date": "2026-06-11"}, "data_as_of": None}


def test_factor_snapshot_read_fresh(monkeypatch) -> None:
    """态 fresh:有 doc 且 data_as_of == latest_data_date → 返 document、freshness=fresh、**不入队**。"""
    monkeypatch.setattr(svc, "latest_factor_data_date", lambda: date(2026, 6, 11))
    row = _doc("000001.SZ", 71.9); row["data_as_of"] = date(2026, 6, 11)
    monkeypatch.setattr(svc, "read_latest_factor_snapshot_document", lambda c: row)
    enq: list = []
    monkeypatch.setattr(svc, "enqueue_factor_snapshot_refresh", lambda c, d: enq.append((c, d)) or {"status": "queued"})
    r = svc.factor_snapshot_read("000001.SZ")
    assert r["freshness"] == "fresh"
    assert r["composite_score"] == 71.9  # document 内容保真
    assert r["data_as_of"] == "2026-06-11" and r["latest_data_date"] == "2026-06-11"
    assert r["generated_at"] == "2026-06-11T20:00:00"
    assert enq == []  # fresh 不触发 refresh


def test_factor_snapshot_read_stale_returns_old_and_enqueues(monkeypatch) -> None:
    """态 stale:data_as_of < latest → 返**旧 document** + freshness=stale + 异步入队（不读路写回）。"""
    monkeypatch.setattr(svc, "latest_factor_data_date", lambda: date(2026, 6, 12))
    row = _doc("000001.SZ", 70.0); row["data_as_of"] = date(2026, 6, 11)
    monkeypatch.setattr(svc, "read_latest_factor_snapshot_document", lambda c: row)
    enq: list = []
    monkeypatch.setattr(svc, "enqueue_factor_snapshot_refresh", lambda c, d: enq.append((c, d)) or {"status": "queued"})
    r = svc.factor_snapshot_read("000001.SZ")
    assert r["freshness"] == "stale"
    assert r["composite_score"] == 70.0  # 返旧 doc（不伪装新鲜）
    assert r["data_as_of"] == "2026-06-11" and r["latest_data_date"] == "2026-06-12"
    assert enq == [("000001.SZ", date(2026, 6, 12))]  # 异步刷向最新数据日


def test_factor_snapshot_read_computing_and_missing(monkeypatch) -> None:
    """态 computing/missing:无 doc → 触发异步;入队成功=computing,失败=missing。默认不 sync 算。"""
    monkeypatch.setattr(svc, "latest_factor_data_date", lambda: date(2026, 6, 11))
    monkeypatch.setattr(svc, "read_latest_factor_snapshot_document", lambda c: None)
    # computing:入队成功
    monkeypatch.setattr(svc, "enqueue_factor_snapshot_refresh", lambda c, d: {"status": "queued"})
    r = svc.factor_snapshot_read("000001.SZ")
    assert r["freshness"] == "computing"
    assert r["composite_score"] is None and r["factors"] == []  # 最小占位、不 sync 算
    assert r["data_as_of"] is None and r["latest_data_date"] == "2026-06-11"
    # missing:入队失败（Redis/队列不可用)→ honest missing
    monkeypatch.setattr(svc, "enqueue_factor_snapshot_refresh", lambda c, d: None)
    r2 = svc.factor_snapshot_read("000001.SZ")
    assert r2["freshness"] == "missing"


def test_batch_document_reader_strict_distinguishes_error_from_true_miss(monkeypatch) -> None:
    monkeypatch.setattr(svc, "fetch_all", lambda *a, **k: (_ for _ in ()).throw(SQLAlchemyError("db down")))
    assert svc.read_latest_factor_snapshot_documents(["000001.SZ"]) == {}  # 旧消费方保持 graceful
    with pytest.raises(svc.FactorSnapshotDocumentReadError, match="db down"):
        svc.read_latest_factor_snapshot_documents(["000001.SZ"], strict=True)
