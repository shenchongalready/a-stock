"""修复车第一批 · 线 C 八项(2026-07-10):SF-1 写库上抛 / DF-1 or100→低置信惩罚 /
DF-3 or50→is-not-None / BZ-1 CAS 守卫 / BZ-2 复活重置 stage / SF-2 peers 上抛 /
SF-3 热榜 degraded / RC-1 选码失败计数。"""
from __future__ import annotations

import inspect
from types import SimpleNamespace
from typing import Any

import pytest
from sqlalchemy.exc import SQLAlchemyError

pytestmark = pytest.mark.unit


# ─────────────── SF-1:因子快照写库失败上抛(不吞成 0) ───────────────

def test_sf1_persist_raises_instead_of_swallowing(monkeypatch):
    import src.services.factor.factor_parts.persistence as pers

    class _Boom:
        def upsert_factor_snapshots(self, rows, *, ingest_batch_id=None):
            raise SQLAlchemyError("db down")

    monkeypatch.setattr(pers, "_TIMESCALE_ANALYTICS", _Boom())
    with pytest.raises(SQLAlchemyError):
        pers.persist_factor_snapshot_rows([{"ts_code": "000001.SZ"}])

    class _Ok:
        def upsert_factor_snapshots(self, rows, *, ingest_batch_id=None):
            return len(rows)

    monkeypatch.setattr(pers, "_TIMESCALE_ANALYTICS", _Ok())
    assert pers.persist_factor_snapshot_rows([{"a": 1}, {"b": 2}]) == 2


def test_sf1_source_assertion_no_swallow():
    import src.services.factor.factor_parts.persistence as pers

    src = inspect.getsource(pers.persist_factor_snapshot_rows)
    assert "except" not in src, "写库吞异常回退(SF-1 复发)"


# ─────────────── DF-1:缺失置信度=低置信(保守向) ───────────────

def _policy(confidence: dict) -> dict:
    from src.services.portfolio.position_sizing_service import _portfolio_policy

    return _portfolio_policy(
        phase="uptrend", risk_level="LOW", confidence=confidence,
        factor_budget={}, stress_tests={}, max_single_weight=0.2,
        max_industry_weight=0.35, max_drawdown_budget=0.12,
    )


def test_df1_missing_confidence_triggers_low_confidence_penalty():
    from src.config import decision_thresholds as th

    missing = _policy({})
    high = _policy({"score": 95.0})
    # 缺失 → 目标仓位吃低置信惩罚(与高置信差 = penalty),confidence_score 诚实为 None
    assert missing["confidence_score"] is None
    assert high["target_equity_exposure"] - missing["target_equity_exposure"] == pytest.approx(
        th.POSITION_LOW_CONFIDENCE_TARGET_PENALTY, abs=1e-9
    )
    assert any("缺失" in r for r in missing["rules"])


def test_df1_none_confidence_blocks_add():
    from src.services.portfolio.position_sizing_service import _suggest_one

    kw: dict[str, Any] = dict(
        weight=0.05, score=95.0, scores={"momentum": 90.0, "quality": 90.0},
        risk_off=False, industry_weight=0.1, max_single_weight=0.2,
        max_industry_weight=0.35, missing_factors=[], factor_budget={},
    )
    action_none, *_ = _suggest_one(confidence_score=None, **kw)
    action_high, *_ = _suggest_one(confidence_score=95.0, **kw)
    assert action_high == "ADD" and action_none != "ADD"  # 缺置信度禁加仓


# ─────────────── DF-3:HOLD 门 is-not-None 口径(不虚造 50) ───────────────

def test_df3_hold_requires_present_factors():
    from src.config import decision_thresholds as th
    from src.services.portfolio.position_sizing_service import _suggest_one

    hold_score = th.POSITION_HOLD_COMPOSITE_CUTOFF  # 过 HOLD 综合门、不过 ADD 门时走 HOLD 分支
    assert hold_score < th.POSITION_ADD_COMPOSITE_CUTOFF
    kw: dict[str, Any] = dict(
        weight=0.05, score=hold_score, risk_off=False, industry_weight=0.1,
        max_single_weight=0.2, max_industry_weight=0.35, missing_factors=[],
        confidence_score=95.0, factor_budget={},
    )
    present, *_ = _suggest_one(scores={"momentum": 90.0, "quality": 90.0}, **kw)
    absent, *_ = _suggest_one(scores={}, **kw)
    assert present == "HOLD" and absent != "HOLD"  # 缺 momentum/quality 不再冒 50 过门


def test_df3_source_assertion_no_or50():
    import src.services.portfolio.position_sizing_service as ps

    # 剥注释后断言(修复注释里描述旧写法属正当)
    code = "\n".join(line.split("#")[0] for line in inspect.getsource(ps).splitlines())
    assert "or 50" not in code and "or 100.0" not in code, "虚造默认值回退(DF-1/DF-3 复发)"


# ─────────────── BZ-1:advance CAS 守卫 ───────────────

def _advance(monkeypatch, *, rowcount: int):
    import src.services.watchlist_stage_service as wss

    captured: dict[str, Any] = {}
    monkeypatch.setattr(wss, "fetch_one", lambda *_a, **_k: {"id": 7, "stage": "CANDIDATE"})

    def fake_execute(sql, params):
        captured["sql"], captured["params"] = sql, params
        return rowcount

    monkeypatch.setattr(wss, "execute", fake_execute)
    before = dict(wss.STAGE_METRICS)
    out = wss.advance_watchlist_stage(1, "000001.SZ", "VERIFYING")
    return wss, captured, before, out


def test_bz1_update_carries_cas_condition(monkeypatch):
    _, captured, _, out = _advance(monkeypatch, rowcount=1)
    assert "COALESCE(stage, 'CANDIDATE') = :expected" in captured["sql"]
    assert captured["params"]["expected"] == "CANDIDATE"
    assert out == {"advanced": True, "from": "CANDIDATE", "to": "VERIFYING"}


def test_bz1_cas_miss_is_noop_with_metric(monkeypatch):
    wss, _, before, out = _advance(monkeypatch, rowcount=0)
    assert out["noop"] is True and out["reason"] == "concurrent_stage_change"
    assert wss.STAGE_METRICS["cas_conflict"] == before["cas_conflict"] + 1
    assert wss.STAGE_METRICS["advanced"] == before["advanced"]  # 没有假 advanced


# ─────────────── BZ-2(第一批):复活修法已被修复车A BZ-1 终态取代(复活=新插,不原地改行) ───────────────

def _upsert(monkeypatch, existing_row: dict):
    import src.services.ops.watchlist_service as ws

    calls: list[tuple[str, dict]] = []

    def fake_fetch_one(sql, params):
        # 修复车A BZ-1 后两处查找均限 status='ACTIVE':模拟该过滤——非 ACTIVE 存量行查不到
        if str(existing_row.get("status") or "").upper() == "ACTIVE":
            return dict(existing_row)
        return None

    monkeypatch.setattr(ws, "fetch_one", fake_fetch_one)

    def fake_execute(sql, params):
        calls.append((sql, params))
        return 1

    monkeypatch.setattr(ws, "execute", fake_execute)
    ws.upsert_watchlist_item(ts_code="000001.SZ", stock_name="平安银行", user_id=1)
    return calls


def test_bz2_archived_row_goes_new_insert_not_in_place_revive(monkeypatch):
    # 修复车A BZ-1 终态:ARCHIVED 旧行不原地复活(K-2:复活=再入池新 CANDIDATE 行、旧行保留)
    calls = _upsert(monkeypatch, {"id": 7, "status": "ARCHIVED", "stage": "ARCHIVED"})
    assert len(calls) == 1 and "INSERT INTO watchlist" in calls[0][0]


def test_bz2_active_row_update_keeps_stage(monkeypatch):
    # 非复活(行本就 ACTIVE)→ UPDATE 完全不碰 stage(流转服务端专有·K-2)
    calls = _upsert(monkeypatch, {"id": 7, "status": "ACTIVE", "stage": "VERIFYING"})
    update_sql = calls[0][0]
    assert "UPDATE watchlist" in update_sql and "stage" not in update_sql


# ─────────────── SF-2:peers DB 失败上抛(engine 记 missing) ───────────────

def test_sf2_peers_failure_propagates(monkeypatch):
    import src.repositories.timescale_store as ts_store
    import src.workflows.stock_analysis.nodes as nodes

    monkeypatch.setattr(nodes, "list_stock_metadata_by_industry", lambda *_a, **_k: [{"ts_code": "000001.SZ", "name": "平安银行"}])

    class _BoomStore:
        def latest_daily_basic_for_codes(self, *, ts_codes, limit):
            raise RuntimeError("db down")

    monkeypatch.setattr(ts_store, "TimescaleHistoricalStore", lambda: _BoomStore())
    with pytest.raises(RuntimeError):
        nodes.compare_industry_node({"stock_basic": {"industry": "银行"}})
    # engine(resilient)对上抛节点记 trace ok=False + missing(engine 行为由 test_workflow_engine 钉)
    src = inspect.getsource(nodes.compare_industry_node)
    assert "except" not in src, "peers 节点内裸吞回退(SF-2 复发)"


# ─────────────── SF-3:热榜失败 degraded 标记 ───────────────

def test_sf3_hot_attribution_degraded_meta(monkeypatch):
    import src.workflows.premarket_workflow as pw

    def boom(**_k):
        raise RuntimeError("502")

    monkeypatch.setattr(pw, "fetch_hot_stocks", boom)
    state: dict[str, Any] = {}
    pw.fetch_hot_attribution_node(state)
    meta = state["hot_attribution_meta"]
    assert meta["degraded"] is True and meta["degrade_reasons"][0]["reason"]
    assert state["hot_stocks"] == [] and state["strong_stocks"] == []

    monkeypatch.setattr(pw, "fetch_hot_stocks", lambda **_k: [])
    monkeypatch.setattr(pw, "attribute_strong_stocks", lambda *_a, **_k: [])
    ok_state: dict[str, Any] = {}
    pw.fetch_hot_attribution_node(ok_state)
    assert ok_state["hot_attribution_meta"] == {"degraded": False}


def test_sf3_prompt_distinguishes_failure_from_empty():
    import src.workflows.premarket_workflow as pw

    src = inspect.getsource(pw._build_user_prompt)
    assert "hot_attribution_meta" in src and "线索缺失" in src  # 源失败≠「今日无强势股」


# ─────────────── RC-1:选码失败计数上报 ───────────────

def test_rc1_selector_failures_reported(monkeypatch):
    import src.services.fundamental.fundamental_incremental_service as fi

    def boom(*_a, **_k):
        raise RuntimeError("db down")

    monkeypatch.setattr(fi, "fetch_all", boom)
    monkeypatch.setattr(fi, "_table_exists", lambda *_a, **_k: True)
    out = fi.list_fundamental_incremental_targets(user_id=None)
    assert out["target_count"] == 0
    # 四个查询型选码源全部失败入账——0 码不再与「无目标」混同
    assert set(out["selector_failures"]) == {"positions", "watchlist", "stock_metadata", "recent_events"}


def test_rc1_no_failures_when_sources_healthy(monkeypatch):
    import src.services.fundamental.fundamental_incremental_service as fi

    monkeypatch.setattr(fi, "fetch_all", lambda *_a, **_k: [])
    monkeypatch.setattr(fi, "_table_exists", lambda *_a, **_k: True)
    out = fi.list_fundamental_incremental_targets(user_id=None)
    assert out["selector_failures"] == {}


# ─────────────── BUG-FACTORHIST-BINDPARAM:SQL 注释 stray 绑定参数 ───────────────

def test_bindparam_factor_history_backfill_no_stray_binds(monkeypatch):
    # 治理① 注释「(2026-07-09):B 路径」的 ASCII :B 曾被 text() 当绑定参数(-- 注释也扫)
    # → factor.history_backfill 必炸。真 parse:text() 编译提取全部绑定名,必须 ⊆ 实际传参。
    from datetime import date as _date

    from sqlalchemy import text as sa_text

    import src.services.factor.factor_history_service as fh

    captured: dict[str, Any] = {}

    def fake_fetch_val(sql, params=None):
        captured["sql"], captured["params"] = sql, params or {}
        return 0

    monkeypatch.setattr(fh, "fetch_val", fake_fetch_val)
    fh._backfill_factor_history_window(
        start_date=_date(2026, 1, 5), end_date=_date(2026, 1, 9),
        ts_codes=["000001.SZ"], ingest_batch_id="t",
    )
    declared = set(sa_text(captured["sql"]).compile().params.keys())
    provided = set(captured["params"].keys())
    assert declared, "SQL 未捕获到绑定参数(测试桩失效)"
    stray = declared - provided
    assert not stray, f"SQL 内 stray 绑定参数(注释冒号类):{stray}"


# ─────────────── rss_track 日期解析:36氪/RFC822/ISO 三格式 ───────────────

def test_rss_timestamp_three_formats():
    from datetime import datetime as _dt

    from src.services.news.rss_track_provider import _rss_timestamp

    # 36氪式:空格分隔+双空格+偏移——修复前 RFC822/通用两级全 miss → 持续新增 NULL published_at
    assert _rss_timestamp("2026-07-10 09:19:37  +0800") == _dt(2026, 7, 10, 9, 19, 37)
    assert _rss_timestamp("2026-07-10 09:19:37 +0800") == _dt(2026, 7, 10, 9, 19, 37)  # 单空格同认
    # RFC822(pubDate 标准·墙钟舍偏移口径)
    assert _rss_timestamp("Fri, 10 Jul 2026 09:19:37 +0800") == _dt(2026, 7, 10, 9, 19, 37)
    # ISO(通用解析路径)
    assert _rss_timestamp("2026-07-10T09:19:37") == _dt(2026, 7, 10, 9, 19, 37)
    # 垃圾/空输入仍诚实 None(不造时间)
    assert _rss_timestamp("not a date") is None and _rss_timestamp(None) is None
