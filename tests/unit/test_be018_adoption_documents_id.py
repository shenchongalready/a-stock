"""BE-018(2026-07-16·裁定=方案 B):采纳链统一 report_documents.id——原 `_source_report_for_user`
只查 reports.id 使纯新体系报告(legacy_report_id=null)采纳彻底断(前端只能禁用)。
兼容窗=显式双字段(source_report_id 恒 documents.id/source_legacy_report_id 承接旧 id·
二选一必填·都传 422·★不做两段猜查:id_collisions=8 同值双行猜必错);继承 5 字段直供+
legacy 回查补 family/portfolio;join 面同源 documents。无真库无网。"""
from __future__ import annotations

import pytest

import src.services.ops.decision_journal_service as journal

pytestmark = pytest.mark.unit

_DOC_ROW = {
    "id": 305, "legacy_report_id": None, "user_id": 7, "account_id": 3,
    "report_type": "stock_analysis", "title": "贵州茅台个股研报", "status": "FINAL",
    "citations": [{"news_id": 1}], "confidence": 0.8,
    "audit_id": "aud-1", "external_audit_id": "ext-1",
}


def _wire(monkeypatch, *, doc_row, legacy_row=None):
    calls: dict = {"fetch_sqls": [], "insert_params": None}

    def fake_fetch_one(sql, params=None):
        calls["fetch_sqls"].append(" ".join(sql.split()))
        if "FROM report_documents" in sql and "legacy_report_id = :legacy_id" in sql:
            return {"id": doc_row["id"]} if doc_row.get("legacy_report_id") == (params or {}).get("legacy_id") else None
        if "FROM report_documents" in sql:
            return dict(doc_row) if (params or {}).get("report_id") == doc_row["id"] else None
        if "FROM reports" in sql:
            return dict(legacy_row) if legacy_row is not None else None
        return None

    monkeypatch.setattr(journal, "fetch_one", fake_fetch_one)
    monkeypatch.setattr(
        journal, "fetch_one_returning",
        lambda sql, params=None: calls.__setitem__("insert_params", params) or {"id": 1, **(params or {})},
    )
    monkeypatch.setattr(journal, "assert_account_owned", lambda **kw: None)
    monkeypatch.setattr(journal, "get_stock_name", lambda ts: "贵州茅台")
    return calls


# ─────────────── ① 纯新行(legacy null)采纳通 ───────────────
def test_pure_new_document_adoption_succeeds(monkeypatch):
    calls = _wire(monkeypatch, doc_row=_DOC_ROW)
    row = journal.create_trade_plan(7, {"ts_code": "600519.SH", "direction": "BUY", "source_report_id": 305})
    p = calls["insert_params"]
    assert p["source_report_id"] == 305  # ★纯新体系报告采纳建卡通(原 404 断链消)
    # 继承字段映射:5 字段 documents 直供
    assert p["account_id"] == 3 and p["audit_id"] == "aud-1" and p["external_audit_id"] == "ext-1"
    assert p["confidence"] == 0.8 and '"news_id": 1' in str(p["citations"])
    assert p["family_id"] is None and p["portfolio_id"] is None  # legacy null=两字段 None(终态)
    assert not any("FROM reports" in s for s in calls["fetch_sqls"])  # 纯新径零回查 reports


# ─────────────── ② legacy 径回归(源 139 同形) ───────────────
def test_legacy_backed_document_inherits_family_portfolio(monkeypatch):
    doc = {**_DOC_ROW, "id": 410, "legacy_report_id": 139}
    calls = _wire(monkeypatch, doc_row=doc, legacy_row={"family_id": 5, "portfolio_id": 9})
    journal.create_trade_plan(7, {"ts_code": "600519.SH", "direction": "BUY", "source_report_id": 410})
    p = calls["insert_params"]
    assert p["family_id"] == 5 and p["portfolio_id"] == 9  # legacy 非空=回查 reports 补齐(过渡)
    assert any("FROM reports" in s and "family_id, portfolio_id" in s for s in calls["fetch_sqls"])


def test_legacy_field_resolves_via_shadow_mapping(monkeypatch):
    doc = {**_DOC_ROW, "id": 410, "legacy_report_id": 139}
    calls = _wire(monkeypatch, doc_row=doc, legacy_row={"family_id": None, "portfolio_id": None})
    journal.create_trade_plan(7, {"ts_code": "600519.SH", "direction": "BUY", "source_legacy_report_id": 139})
    assert calls["insert_params"]["source_report_id"] == 410  # ★写入归一存 documents.id(非旧 139)
    mapping_sql = next(s for s in calls["fetch_sqls"] if "legacy_report_id = :legacy_id" in s)
    assert "OR" not in mapping_sql.split("WHERE")[1].split("AND")[0]  # 映射径单字段精确(无猜查)


# ─────────────── ③ 撞值双行不误配(documents.id==别家 reports.id) ───────────────
def test_id_collision_never_guesses(monkeypatch):
    # 构造:documents.id=305 与「别家 reports.id=305」同值——新径只按 documents 表取(表名钉死);
    # legacy 径只按 legacy_report_id 映射(无 d.id=:rid OR legacy=:rid 猜查形)
    calls = _wire(monkeypatch, doc_row=_DOC_ROW)
    journal.create_trade_plan(7, {"ts_code": "600519.SH", "direction": "BUY", "source_report_id": 305})
    source_sql = next(s for s in calls["fetch_sqls"] if "id = :report_id" in s)
    assert "FROM report_documents" in source_sql and "FROM reports" not in source_sql
    assert "legacy_report_id = :report_id" not in source_sql  # ★无两段猜查(裁定钉死)


def test_legacy_without_shadow_is_honest_404(monkeypatch):
    _wire(monkeypatch, doc_row=_DOC_ROW)  # doc legacy=None → 映射 miss
    with pytest.raises(LookupError):
        journal.create_trade_plan(7, {"ts_code": "600519.SH", "direction": "BUY", "source_legacy_report_id": 999})


# ─────────────── ④ 双传/都缺=422(route Pydantic)+服务层同判兜底 ───────────────
def test_route_model_rejects_both_and_neither():
    from pydantic import ValidationError

    from src.api.decision_journal_routes import TradePlanCreate

    base = {"ts_code": "600519.SH", "direction": "BUY"}
    with pytest.raises(ValidationError):  # 都传=冲突 422
        TradePlanCreate(**base, source_report_id=305, source_legacy_report_id=139)
    with pytest.raises(ValidationError):  # 都缺=必填 422
        TradePlanCreate(**base)
    assert TradePlanCreate(**base, source_report_id=305).source_report_id == 305
    assert TradePlanCreate(**base, source_legacy_report_id=139).source_legacy_report_id == 139


def test_service_layer_same_guard(monkeypatch):
    _wire(monkeypatch, doc_row=_DOC_ROW)
    with pytest.raises(ValueError):
        journal.create_trade_plan(7, {"ts_code": "600519.SH", "direction": "BUY",
                                      "source_report_id": 305, "source_legacy_report_id": 139})
    with pytest.raises(ValueError):
        journal.create_trade_plan(7, {"ts_code": "600519.SH", "direction": "BUY"})


# ─────────────── ⑤ join 面同源 documents ───────────────
def test_get_trade_plan_joins_documents(monkeypatch):
    captured: dict = {}
    monkeypatch.setattr(
        journal, "fetch_one",
        lambda sql, params=None: captured.update(sql=" ".join(sql.split())) or {"id": 1, "source_report_title": "t"},
    )
    journal.get_trade_plan(7, 1)
    assert "LEFT JOIN report_documents rd ON rd.id = tp.source_report_id" in captured["sql"]
    assert "JOIN reports" not in captured["sql"]  # 旧表 join 死法(撞值行错标题源)
    assert "rd.title AS source_report_title" in captured["sql"] and "rd.report_type AS source_report_type" in captured["sql"]


# ─────────────── 回炉(B-P2-01 实例):继承 NULL——model_dump 键恒在值 None ───────────────
# route model_dump 后未传字段=键在值 None → dict.get(key, default) 的 default 永不生效
# =account_id/portfolio_id 继承 source 失效(真核 FAIL)。修=service 层 None-coalesce 两行。
def test_null_account_and_portfolio_inherit_from_source(monkeypatch):
    doc = {**_DOC_ROW, "id": 410, "legacy_report_id": 139}
    calls = _wire(monkeypatch, doc_row=doc, legacy_row={"family_id": 5, "portfolio_id": 9})
    # model_dump 形:键在值 None(非键缺失)
    journal.create_trade_plan(7, {
        "ts_code": "600519.SH", "direction": "BUY", "source_report_id": 410,
        "account_id": None, "portfolio_id": None,
    })
    p = calls["insert_params"]
    assert p["account_id"] == 3   # ★None → 继承 source(documents 行 account_id=3)
    assert p["portfolio_id"] == 9  # ★None → 继承 source(legacy 回查行 portfolio_id=9)


def test_explicit_values_beat_source(monkeypatch):
    monkeypatch.setattr(journal, "assert_account_owned", lambda **kw: None)
    calls = _wire(monkeypatch, doc_row=dict(_DOC_ROW))
    journal.create_trade_plan(7, {
        "ts_code": "600519.SH", "direction": "BUY", "source_report_id": 305,
        "account_id": 42, "portfolio_id": 77,
    })
    p = calls["insert_params"]
    assert p["account_id"] == 42 and p["portfolio_id"] == 77  # 传真值=用户胜(不被 source 覆盖)
