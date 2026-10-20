"""B-4 · forward-only guard + 五转移 + 当前态建仓/清仓 + 池外持仓 + fill 锚 + 失败打点。无真库。"""
from __future__ import annotations

import pytest

import src.services.watchlist_stage_service as svc

pytestmark = pytest.mark.unit


def _wire_row(monkeypatch, stage: str | None, *, cap_exec: list | None = None, cap_archive: list | None = None):
    row = None if stage is None else {"id": 21, "stage": stage}
    monkeypatch.setattr(svc, "fetch_one", lambda sql, params: row)
    # BZ-1(2026-07-10)后 execute 返回值=rowcount 参与 CAS 判定,桩须返 1(命中一行)
    monkeypatch.setattr(svc, "execute", lambda sql, params: ((cap_exec.append((sql, params)) if cap_exec is not None else None) or 1))
    monkeypatch.setattr(svc, "archive_watchlist_item", lambda code, **kw: (cap_archive.append((code, kw)) if cap_archive is not None else None) or {"archived": True})


# ─────────────── forward-only guard ───────────────
def test_advance_forward_only_and_idempotent(monkeypatch):
    cap: list = []
    _wire_row(monkeypatch, "CANDIDATE", cap_exec=cap)
    out = svc.advance_watchlist_stage(7, "600519.SH", "VERIFYING")
    assert out == {"advanced": True, "from": "CANDIDATE", "to": "VERIFYING"}
    assert "stage = :stage" in cap[0][0] and "stage_changed_at = now()" in cap[0][0]

    cap.clear()
    _wire_row(monkeypatch, "DECIDED", cap_exec=cap)
    assert svc.advance_watchlist_stage(7, "600519.SH", "VERIFIED") == {"noop": True, "stage": "DECIDED"}  # 只进不退
    assert svc.advance_watchlist_stage(7, "600519.SH", "DECIDED") == {"noop": True, "stage": "DECIDED"}  # 已 ≥target 幂等
    assert not cap  # no-op 不写库

    with pytest.raises(ValueError):
        svc.advance_watchlist_stage(7, "600519.SH", "BOGUS")


def test_advance_to_archived_uses_archive_helper(monkeypatch):
    cap_archive: list = []
    cap_exec: list = []
    _wire_row(monkeypatch, "HOLDING", cap_exec=cap_exec, cap_archive=cap_archive)
    out = svc.advance_watchlist_stage(7, "600519.SH", "ARCHIVED")
    assert out["to"] == "ARCHIVED"
    assert cap_archive[0][0] == "600519.SH" and cap_archive[0][1]["row_id"] == 21  # uq 释放纪律·锁行
    assert not cap_exec  # 不走裸 UPDATE(禁两步分改)


def test_advance_not_in_pool_skips(monkeypatch):
    _wire_row(monkeypatch, None)
    assert svc.advance_watchlist_stage(7, "600519.SH", "VERIFIED") == {"skipped": True, "reason": "not_in_pool"}


# ─────────────── hook 包装:失败打点+计数(小刀1) ───────────────
def test_hook_failure_logged_and_counted(monkeypatch):
    monkeypatch.setattr(svc, "advance_watchlist_stage", lambda *a: (_ for _ in ()).throw(RuntimeError("db down")))
    before = svc.STAGE_METRICS["hook_failed"]
    assert svc.advance_stage_safely(7, "600519.SH", "VERIFIED", hook="save_report") is None  # 吞异常不打挂
    assert svc.STAGE_METRICS["hook_failed"] == before + 1  # 必计数
    assert svc.advance_stage_safely(None, "600519.SH", "VERIFIED", hook="x") is None  # 缺参静默


# ─────────────── VERIFYING(③)/VERIFIED/DECIDED 触发点在位 ───────────────
def test_transition_hooks_wired():
    import inspect
    import src.api.stock_routes as routes
    import src.services.report.report_service as report
    import src.services.ops.decision_journal_service as journal

    assert '"VERIFYING"' in inspect.getsource(routes._enqueue_stock_analysis_task)  # enqueue 时互斥标记
    assert '"VERIFIED"' in inspect.getsource(report.save_report)  # 完成→VERIFIED(白名单内)
    src_create = inspect.getsource(journal.create_trade_plan)
    assert '"DECIDED"' in src_create and 'status != "DRAFT"' in src_create  # 小刀2:草稿不推进
    assert '"DECIDED"' in inspect.getsource(journal.update_trade_plan)  # 离开 DRAFT 确认时点


# ─────────────── 当前态检测:建仓→HOLDING + 池外建行 + fill 锚;清仓→ARCHIVED ───────────────
def _wire_sync(monkeypatch, *, held, holding_rows, advance_results):
    calls = {"advance": [], "bypass": [], "fill": []}

    def fake_fetch_all(sql, params):
        if "account_positions" in sql:
            return held
        if "FROM watchlist" in sql:
            return holding_rows
        return []

    monkeypatch.setattr(svc, "fetch_all", fake_fetch_all)
    monkeypatch.setattr(svc, "advance_watchlist_stage", lambda uid, code, target: calls["advance"].append((uid, code, target)) or advance_results.get((uid, code, target), {"noop": True}))
    # NAME-SYNC 后签名带 stock_name(mock 靶随真签名走,防 TypeError 被 except 收成假失败)
    monkeypatch.setattr(svc, "_create_bypass_holding_row", lambda uid, code, stock_name=None: calls["bypass"].append((uid, code)))
    monkeypatch.setattr(svc, "_match_fill_anchor", lambda uid, code: calls["fill"].append((uid, code)) or {"id": 1})
    return calls


def test_sync_open_position_advances_and_links_fill(monkeypatch):
    calls = _wire_sync(
        monkeypatch,
        held=[{"user_id": 7, "ts_code": "600519.SH"}],  # quantity 0→>0 后当前态=持有
        holding_rows=[],
        advance_results={(7, "600519.SH", "HOLDING"): {"advanced": True, "from": "DECIDED", "to": "HOLDING"}},
    )
    out = svc.sync_stages_from_positions(user_id=7)
    assert out["advanced_holding"] == 1 and out["fill_linked"] == 1  # 建仓推进 + fill 锚 linker 调用
    assert calls["fill"] == [(7, "600519.SH")] and not calls["bypass"]


def test_sync_bypass_funnel_creates_holding_row(monkeypatch):
    calls = _wire_sync(
        monkeypatch,
        held=[{"user_id": 7, "ts_code": "300750.SZ"}],
        holding_rows=[],
        advance_results={(7, "300750.SZ", "HOLDING"): {"skipped": True, "reason": "not_in_pool"}},  # 洞二:池外
    )
    out = svc.sync_stages_from_positions(user_id=7)
    assert out["created_bypass"] == 1 and calls["bypass"] == [(7, "300750.SZ")]


def test_bypass_row_sql_marks_position_sync(monkeypatch):
    cap: list = []
    monkeypatch.setattr(svc, "execute", lambda sql, params: cap.append((sql, params)))
    svc._create_bypass_holding_row(7, "300750.sz", stock_name="宁德时代")
    sql, params = cap[0]
    assert "'POSITION_SYNC'" in sql and "'HOLDING'" in sql and "bypass_funnel" in sql  # 洞二标记
    assert params == {"user_id": 7, "ts_code": "300750.SZ", "stock_name": "宁德时代"}  # NAME-SYNC:持仓名随建行落库


def test_sync_closed_position_archives(monkeypatch):
    calls = _wire_sync(
        monkeypatch,
        held=[],  # 现持仓 0
        holding_rows=[{"user_id": 7, "ts_code": "600519.SH"}],  # 曾 HOLDING
        advance_results={(7, "600519.SH", "ARCHIVED"): {"advanced": True, "from": "HOLDING", "to": "ARCHIVED"}},
    )
    out = svc.sync_stages_from_positions(user_id=7)
    assert out["archived"] == 1
    assert (7, "600519.SH", "ARCHIVED") in calls["advance"]  # 走唯一入口 → 内部 archive(uq 纪律)


def test_sync_catchup_is_idempotent(monkeypatch):
    # 兜底扫追平:hook 漏一次(advance 已 HOLDING → noop)、兜底重扫无重复副作用
    calls = _wire_sync(
        monkeypatch,
        held=[{"user_id": 7, "ts_code": "600519.SH"}],
        holding_rows=[{"user_id": 7, "ts_code": "600519.SH"}],  # 已 HOLDING 且仍持有
        advance_results={(7, "600519.SH", "HOLDING"): {"noop": True, "stage": "HOLDING"}},
    )
    out = svc.sync_stages_from_positions(user_id=None)  # 全量兜底
    assert out["advanced_holding"] == 0 and out["created_bypass"] == 0 and out["archived"] == 0
    assert not calls["fill"]  # 已 HOLDING(noop 非新建仓)不重试 fill 锚


# ─────────────── fill 锚 matcher:open plan × 最新同向成交 → link_trade ───────────────
def test_match_fill_anchor_calls_linker(monkeypatch):
    cap_sql: list = []

    def fake_fetch_one(sql, params):
        cap_sql.append(sql)
        if "trade_plans" in sql:
            return {"id": 11, "direction": "BUY"}
        return {"id": 99}  # account_trades

    monkeypatch.setattr(svc, "fetch_one", fake_fetch_one)
    linked: list = []
    import src.services.ops.decision_journal_service as journal

    monkeypatch.setattr(journal, "link_trade", lambda uid, pid, tid: linked.append((uid, pid, tid)) or {"id": pid})
    out = svc._match_fill_anchor(7, "600519.SH")
    assert out == {"id": 11} and linked == [(7, 11, 99)]  # 复用 decision_journal linker(fill 锚)
    assert "linked_trade_id IS NULL" in cap_sql[0] and "NOT IN ('DRAFT'" in cap_sql[0]  # open plan 口径
