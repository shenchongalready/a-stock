"""ADJ-T0(2026-07-15·台账「adj_factors 滞后根因探针」四裁定):调度目标日修正——
①晨间 T0 job(target=当日·不继承 daily T-1 gate·非交易日跳过) ②enrichment target=当前
open trade date(替 min(core_latest) 继承 T-1) ③catchup 执行侧核心推进后重算 enrichment
缺口(end_date 跟终态) ④降级文案仅尾部未追平时带「复权因子截至 YYYY-MM-DD」。无真库。"""
from __future__ import annotations

from datetime import date, datetime, timedelta

import pytest

import src.services.data_sync.data_incremental_schedule_service as sched
from src.services.market.price_adjustment_service import complete_qfq_rows

pytestmark = pytest.mark.unit


# ─────────────── ① 晨间 T0 决策 ───────────────
def _wire_morning(monkeypatch, *, today_open, adj_latest):
    monkeypatch.setattr(sched, "_today_trade_date", lambda today, *, exchange="SSE": today if today_open else None)
    monkeypatch.setattr(sched, "latest_dataset_dates", lambda ds: {"adj_factors": adj_latest})
    monkeypatch.setattr(sched, "_open_trade_dates", lambda start, end, **kw: [start, end] if start != end else [start])


def test_morning_decision_targets_today_not_t_minus_1(monkeypatch):
    _wire_morning(monkeypatch, today_open=True, adj_latest=date(2026, 7, 14))
    out = sched.build_morning_adj_factor_decision(now=datetime(2026, 7, 15, 9, 25))
    assert out["should_queue"] is True and out["reason"] == "morning_adj_factor_t0"
    assert out["payload"]["end_date"] == "2026-07-15"  # ★target=当日(不继承 daily 的 lag_days=1)
    assert out["payload"]["datasets"] == ["adj_factors"]
    assert out["idempotency_suffix"].startswith("2026-07-15:")


def test_morning_decision_skips_non_trade_day(monkeypatch):
    _wire_morning(monkeypatch, today_open=False, adj_latest=date(2026, 7, 14))
    out = sched.build_morning_adj_factor_decision(now=datetime(2026, 7, 18, 9, 25))
    assert out["should_queue"] is False and out["reason"] == "not_open_trade_day"


def test_morning_decision_idempotent_when_already_current(monkeypatch):
    _wire_morning(monkeypatch, today_open=True, adj_latest=date(2026, 7, 15))
    out = sched.build_morning_adj_factor_decision(now=datetime(2026, 7, 15, 9, 25))
    assert out["should_queue"] is False and out["reason"] == "already_synced"


def test_morning_idempotency_suffix_changes_with_target_day(monkeypatch):
    _wire_morning(monkeypatch, today_open=True, adj_latest=date(2026, 7, 14))
    d1 = sched.build_morning_adj_factor_decision(now=datetime(2026, 7, 15, 9, 25))
    _wire_morning(monkeypatch, today_open=True, adj_latest=date(2026, 7, 15))

    def open_next(today, *, exchange="SSE"):
        return today

    monkeypatch.setattr(sched, "_today_trade_date", open_next)
    d2 = sched.build_morning_adj_factor_decision(now=datetime(2026, 7, 16, 9, 25))
    assert d1["idempotency_suffix"] != d2["idempotency_suffix"]  # 幂等键随目标日变(次日不被昨日键挡)


# ─────────────── ② enrichment target=当前 open trade date ───────────────
def test_enrichment_target_is_calendar_today_not_core_latest(monkeypatch):
    # 根因场景复刻:20:30 时 daily 本地=07-13(20:00 job T-1 gate)·当日 07-14 为交易日
    def fake_latest(datasets):
        keys = list(datasets)
        if "daily" in keys:
            return {"daily": date(2026, 7, 13), "daily_basic": date(2026, 7, 13)}
        return {key: date(2026, 7, 13) for key in keys}

    monkeypatch.setattr(sched, "latest_dataset_dates", fake_latest)
    monkeypatch.setattr(sched, "_open_trade_dates", lambda start, end, **kw: [start, end] if start != end else [start])
    monkeypatch.setattr(sched, "_latest_closed_trade_date", lambda today, *, exchange="SSE", lag_days=1: date(2026, 7, 14) if lag_days == 0 else date(2026, 7, 13))
    out = sched.build_postmarket_enrichment_decision(now=datetime(2026, 7, 14, 20, 30))
    assert out["should_queue"] is True
    assert out["payload"]["end_date"] == "2026-07-14"  # ★当日(修前=min(core)=07-13「跑成功≠跑对日」)
    assert "2026-07-14" in out["idempotency_suffix"]  # 幂等键随目标日变


# ─────────────── ③ catchup 执行侧重算 enrichment 缺口 ───────────────
def test_catchup_recomputes_enrichment_after_market_advance(monkeypatch):
    import src.services.task_handler_parts.data_plans as plans
    import src.services.data_sync.data_catchup_plan_service as plan_svc

    # 静态 plan:只有 market_incremental_catchup(enrichment 缺口按执行前边界不可见=根因)
    static_plan = {
        "status": "ready",
        "target_trade_date": "2026-07-14",
        "actions": [{
            "sequence": 10, "action_id": "market_incremental_catchup", "readiness": "ready_to_queue",
            "task_type": "market.incremental_sync",
            "payload": {"days_back": 2, "datasets": ["daily"], "end_date": "2026-07-14"},
        }],
    }
    executed: list = []
    monkeypatch.setattr(plans, "build_data_catchup_plan", lambda **kw: static_plan)
    monkeypatch.setattr(plans, "update_task_progress", lambda *a, **kw: None)
    monkeypatch.setattr(plans, "is_task_cancellation_requested", lambda task_id: False)
    monkeypatch.setattr(plans, "get_task_handler", lambda task_type: (lambda tid, p: executed.append((task_type, p)) or {"ok": True}))
    # 重算侧:核心推进后 daily=07-14·adj 仍 07-13 → followup action 出
    monkeypatch.setattr(
        plan_svc, "latest_dataset_dates",
        lambda ds: {k: (date(2026, 7, 14) if k in ("daily", "daily_basic") else date(2026, 7, 13)) for k in ds},
    )
    monkeypatch.setattr(
        plan_svc,
        "_canonical_pipeline_readiness",
        lambda **kw: {"research_ready": True, "event_ready": True},
    )
    out = plans._data_catchup_once_task(1, {"max_market_days_back": 60})
    ids = [r["action_id"] for r in out["results"]]
    assert ids[0] == "market_incremental_catchup"
    assert ids[1] == "market_enrichment_catchup(post-market-recompute)"  # ★核心推进后重算并执行
    recompute_payload = executed[1][1]
    assert recompute_payload["end_date"] == "2026-07-14"  # end_date 跟核心行情终态
    assert "adj_factors" in recompute_payload["datasets"]
    assert out["ok_count"] == 2


def test_catchup_no_recompute_when_enrichment_already_current(monkeypatch):
    import src.services.task_handler_parts.data_plans as plans
    import src.services.data_sync.data_catchup_plan_service as plan_svc

    static_plan = {
        "status": "ready", "target_trade_date": "2026-07-14",
        "actions": [{
            "sequence": 10, "action_id": "market_incremental_catchup", "readiness": "ready_to_queue",
            "task_type": "market.incremental_sync",
            "payload": {"days_back": 2, "datasets": ["daily"], "end_date": "2026-07-14"},
        }],
    }
    monkeypatch.setattr(plans, "build_data_catchup_plan", lambda **kw: static_plan)
    monkeypatch.setattr(plans, "update_task_progress", lambda *a, **kw: None)
    monkeypatch.setattr(plans, "is_task_cancellation_requested", lambda task_id: False)
    monkeypatch.setattr(plans, "get_task_handler", lambda task_type: (lambda tid, p: {"ok": True}))
    monkeypatch.setattr(plan_svc, "latest_dataset_dates", lambda ds: {k: date(2026, 7, 14) for k in ds})  # 全追平
    monkeypatch.setattr(
        plan_svc,
        "_canonical_pipeline_readiness",
        lambda **kw: {"research_ready": True, "event_ready": True},
    )
    out = plans._data_catchup_once_task(1, {})
    assert [r["action_id"] for r in out["results"]] == ["market_incremental_catchup"]  # 零缺口不加动作


# ─────────────── ⑤ quote_sync(20:00)target=当日 ───────────────
def test_quote_sync_targets_today_lag_zero(monkeypatch):
    captured: dict = {}

    def fake_calendar(today, *, exchange="SSE", lag_days=1):
        captured["lag_days"] = lag_days
        return today - timedelta(days=lag_days)

    monkeypatch.setattr(sched, "_latest_closed_trade_date", fake_calendar)
    monkeypatch.setattr(sched, "latest_dataset_dates", lambda ds: {key: date(2026, 7, 14) for key in ds})
    monkeypatch.setattr(sched, "_open_trade_dates", lambda start, end, **kw: [start, end] if start != end else [start])
    out = sched.build_postmarket_incremental_decision(now=datetime(2026, 7, 15, 20, 0))
    assert captured["lag_days"] == 0  # ★T-1 源头修正(Tushare daily 15-16 点入库·20:00 稳)
    assert out["should_queue"] is True and out["payload"]["end_date"] == "2026-07-15"


# ─────────────── ⑥ followup gate:target 跟数据·跳过日次日补跑 ───────────────
def _wire_followup(monkeypatch, latest_map):
    monkeypatch.setattr(sched, "latest_dataset_dates", lambda ds: {key: latest_map.get(key) for key in ds})


def test_followup_target_follows_data_normal_night_runs_today(monkeypatch):
    # 正常晚:⑤修后 quote 已推当日 → 研究链当晚跑当日(T+1 提前到 T·产品收益)
    _wire_followup(monkeypatch, {"daily": date(2026, 7, 15), "daily_basic": date(2026, 7, 15), "adj_factors": date(2026, 7, 15)})
    out = sched.build_postmarket_followup_decision(
        now=datetime(2026, 7, 15, 21, 0), required_datasets=["daily", "daily_basic", "adj_factors"]
    )
    assert out["should_queue"] is True and out["idempotency_suffix"] == "2026-07-15"


def test_followup_late_night_then_next_day_catchup_rerun(monkeypatch):
    # ★跳过日次日补跑路径(增补⑥钉):迟到晚 target=昨日·幂等键与昨晚同=create_task_run
    # 幂等去重(不重日);catchup 补数后 gate 再评 target=补上的日=新键(不丢日)
    _wire_followup(monkeypatch, {"daily": date(2026, 7, 14), "adj_factors": date(2026, 7, 14)})
    late_night = sched.build_postmarket_followup_decision(
        now=datetime(2026, 7, 15, 21, 0), required_datasets=["daily", "adj_factors"]
    )
    assert late_night["should_queue"] is True
    assert late_night["idempotency_suffix"] == "2026-07-14"  # 与昨晚同键 → enqueue 幂等去重=诚实跳过

    _wire_followup(monkeypatch, {"daily": date(2026, 7, 15), "adj_factors": date(2026, 7, 15)})  # catchup 已补数
    rerun = sched.build_postmarket_followup_decision(
        now=datetime(2026, 7, 16, 8, 0), min_ready_hour=0, required_datasets=["daily", "adj_factors"]
    )
    assert rerun["should_queue"] is True
    assert rerun["idempotency_suffix"] == "2026-07-15"  # 新键 → 该日研究链补跑(不丢日)


def test_followup_missing_dataset_skips_honestly(monkeypatch):
    _wire_followup(monkeypatch, {"daily": date(2026, 7, 15), "adj_factors": None})
    out = sched.build_postmarket_followup_decision(
        now=datetime(2026, 7, 15, 21, 0), required_datasets=["daily", "adj_factors"]
    )
    assert out["should_queue"] is False and out["reason"] == "required_market_data_missing"
    assert out["stale_datasets"] == ["adj_factors"]


# ─────────────── ⑦ 数据就绪 watcher ───────────────
import src.services.data_sync.data_ready_watcher_service as watcher


class _FakeClient:
    def __init__(self, ready_anchors: set[str]):
        self.calls: list[tuple[str, str]] = []
        self._ready = ready_anchors

    def get_daily_quotes(self, ts_code, *, start_date=None, end_date=None):
        self.calls.append(("daily", ts_code))
        return [{"close": 10}] if ts_code in self._ready else []

    def get_adj_factor(self, ts_code, *, start_date=None, end_date=None):
        self.calls.append(("adj", ts_code))
        return [{"adj_factor": 1.1}] if ts_code in self._ready else []


def _wire_watcher(monkeypatch, *, marks=None, counts=None):
    """marks=已置命中标记集合;counts=三集当日行数。"""
    state = {"marks": set(marks or ()), "sync": [], "research": 0}
    monkeypatch.setattr(watcher, "_is_marked", lambda kind, target: kind in state["marks"])
    monkeypatch.setattr(watcher, "_mark_done", lambda kind, target: state["marks"].add(kind))
    monkeypatch.setattr(
        watcher, "local_ready_counts",
        lambda target, *, min_rows: {
            "counts": counts or {}, "min_rows": min_rows,
            "ok": {k: (counts or {}).get(k, 0) >= min_rows for k in watcher.READY_TABLES},
            "all_ok": all((counts or {}).get(k, 0) >= min_rows for k in watcher.READY_TABLES),
        },
    )
    return state


def _tick(state, client, *, now):
    return watcher.run_data_ready_watcher_tick(
        now=now,
        target=date(2026, 7, 15),
        client_factory=lambda: client,
        enqueue_sync=lambda kind, datasets, day: state["sync"].append((kind, tuple(datasets), day)) or {"queued": True},
        enqueue_research=lambda day: state.__setitem__("research", state["research"] + 1) or {"queued": True},
    )


def test_watcher_multi_anchor_saves_single_anchor_suspension(monkeypatch):
    # ★单锚(000001.SZ)停牌假阴 → 第二锚(600519.SH)救回=命中
    state = _wire_watcher(monkeypatch, counts={})
    client = _FakeClient(ready_anchors={"600519.SH"})
    out = _tick(state, client, now=datetime(2026, 7, 15, 9, 30))  # adj 窗内
    assert state["sync"] == [("adj_factors", ("adj_factors",), date(2026, 7, 15))]
    assert "probe:adj_factors" in state["marks"]  # 命中即停标记
    assert any("anchor=600519.SH" in a for a in out["actions"])
    assert [c for c in client.calls if c[0] == "adj"] == [("adj", "000001.SZ"), ("adj", "600519.SH")]


def test_watcher_outside_window_gives_up_no_probe(monkeypatch):
    state = _wire_watcher(monkeypatch, counts={})
    client = _FakeClient(ready_anchors={"000001.SZ"})
    out = _tick(state, client, now=datetime(2026, 7, 15, 21, 30))  # 两窗皆外(窗末已过=放弃·兜底归定时)
    assert not state["sync"] and not client.calls  # 零探针零 sync
    assert out["in_any_window"] is False


def test_watcher_research_needs_all_three_sets(monkeypatch):
    # 两集过阈一集短(部分入库)→ 不触发·不标 done;三集齐 → 触发一次
    state = _wire_watcher(monkeypatch, marks={"probe:adj_factors", "probe:daily"},
                          counts={"daily": 5525, "daily_basic": 5525, "adj_factors": 1200})
    out = _tick(state, _FakeClient(set()), now=datetime(2026, 7, 15, 16, 0))
    assert state["research"] == 0 and "research" not in state["marks"]  # ★短集不标 done
    assert out["research"]["pending"] is True

    _wire_watcher_counts = {"daily": 5525, "daily_basic": 5525, "adj_factors": 5525}
    state2 = _wire_watcher(monkeypatch, marks={"probe:adj_factors", "probe:daily"}, counts=_wire_watcher_counts)
    _tick(state2, _FakeClient(set()), now=datetime(2026, 7, 15, 16, 10))
    assert state2["research"] == 1 and "research" in state2["marks"]  # 三集齐才触发(下一 tick 自愈)


def test_watcher_idempotent_never_reruns(monkeypatch):
    # 幂等:probe 已标=不再探;research 已标=不再 enqueue(叠加 enqueue 层同键 create_task_run 去重)
    state = _wire_watcher(monkeypatch, marks={"probe:adj_factors", "probe:daily", "research"},
                          counts={"daily": 5525, "daily_basic": 5525, "adj_factors": 5525})
    client = _FakeClient(ready_anchors={"000001.SZ"})
    out = _tick(state, client, now=datetime(2026, 7, 15, 16, 0))
    assert not client.calls and not state["sync"] and state["research"] == 0
    assert "research:already_done" in out["actions"]


def test_watcher_probe_error_is_not_ready(monkeypatch):
    # 探针异常=未就绪(诚实·下一 tick 再试)·绝不误触发
    class _BoomClient:
        def get_adj_factor(self, *a, **kw):
            raise RuntimeError("tushare down")

        def get_daily_quotes(self, *a, **kw):
            raise RuntimeError("tushare down")

    state = _wire_watcher(monkeypatch, counts={})
    out = _tick(state, _BoomClient(), now=datetime(2026, 7, 15, 9, 30))
    assert not state["sync"] and "probe:adj_factors:not_ready" in out["actions"]
    assert "probe:adj_factors" not in state["marks"]  # 未命中不标=下一 tick 再探


# ─────────────── handler 级 smoke(热修·治测试盲区:靶测 mock 服务层没触 jobs.py 引用行,
# build_morning_adj_factor_decision 漏 import 的 NameError 单测全绿溜到真库首夜) ───────────────
def test_all_touched_handlers_smoke_no_nameerror(monkeypatch):
    import src.schedulers.jobs as jobs

    monkeypatch.setattr(jobs.config_service, "is_system_tushare_configured", lambda: True)
    monkeypatch.setattr(jobs, "_enqueue_scheduler_task", lambda **kw: {"queued": True, **kw})

    # ① 晨间 T0(NameError 现场:decision 名必须在 jobs 命名空间可解析——先真解析再打桩)
    assert jobs.build_morning_adj_factor_decision is not None
    monkeypatch.setattr(jobs, "build_morning_adj_factor_decision", lambda **kw: {"should_queue": False, "reason": "already_synced"})
    out = jobs.job_morning_adj_factor_sync({})
    assert out["skipped"] is True and out["reason"] == "already_synced"
    monkeypatch.setattr(jobs, "build_morning_adj_factor_decision",
                        lambda **kw: {"should_queue": True, "payload": {"datasets": ["adj_factors"]}, "idempotency_suffix": "2026-07-15:1"})
    assert jobs.job_morning_adj_factor_sync({})["queued"] is True

    # ② enrichment(target 签名变过)
    monkeypatch.setattr(jobs, "build_postmarket_enrichment_decision", lambda **kw: {"should_queue": False, "reason": "already_synced"})
    assert jobs.job_postmarket_enrichment_sync({})["skipped"] is True

    # ⑤ quote_sync(decision 签名变过)
    monkeypatch.setattr(jobs, "build_postmarket_incremental_decision", lambda **kw: {"should_queue": False, "reason": "already_synced"})
    assert jobs.job_postmarket_quote_sync({})["skipped"] is True

    # ⑥ research pipeline(gate + 提取的入队单点)
    monkeypatch.setattr(jobs, "build_postmarket_followup_decision",
                        lambda **kw: {"should_queue": True, "reason": "ready", "target_trade_date": "2026-07-15", "idempotency_suffix": "2026-07-15"})
    out = jobs.job_postmarket_research_snapshot_pipeline({})
    assert out["queued"] is True and out["idempotency_key"] == "scheduler:postmarket_research_snapshot_pipeline:2026-07-15"

    # ⑦ watcher(handler 内交易日闸门+tick 委托)
    import src.services.data_sync.data_incremental_schedule_service as sched_mod
    monkeypatch.setattr(sched_mod, "_today_trade_date", lambda today, *, exchange="SSE": None)
    assert jobs.job_data_ready_watcher({})["reason"] == "not_open_trade_day"
    monkeypatch.setattr(sched_mod, "_today_trade_date", lambda today, *, exchange="SSE": today)
    import src.services.data_sync.data_ready_watcher_service as watcher_mod
    monkeypatch.setattr(watcher_mod, "run_data_ready_watcher_tick", lambda **kw: {"actions": [], "in_any_window": False})
    assert jobs.job_data_ready_watcher({})["in_any_window"] is False


# ─────────────── ④ 降级文案:仅尾部未追平带具体日期 ───────────────
def _adj_rows(spec: list[tuple[str, float | None]]) -> dict:
    rows = [{"trade_date": d, "adj_factor": f, "close_adj": 10.0} for d, f in spec]
    return {"rows": rows, "adjusted": True, "mode": "qfq"}


def test_qfq_tail_lag_reason_carries_as_of_date():
    adjustment = _adj_rows([("2026-07-11", 1.1), ("2026-07-12", 1.1), ("2026-07-13", 1.1),
                            ("2026-07-14", None), ("2026-07-15", None)])
    rows, meta = complete_qfq_rows(adjustment)
    assert rows == [] and meta["degraded"] is True
    reason = meta["degrade_reasons"][0]["reason"]
    assert "复权因子截至 2026-07-13" in reason and "2 个交易日" in reason  # ★带具体日期


def test_qfq_scattered_missing_keeps_generic_reason():
    adjustment = _adj_rows([("2026-07-11", 1.1), ("2026-07-12", None), ("2026-07-13", 1.1)])
    rows, meta = complete_qfq_rows(adjustment)
    reason = meta["degrade_reasons"][0]["reason"]
    assert "复权因子截至" not in reason and "1/3 行缺少 adj_factor" in reason  # 历史散缺≠调度滞后·不误标


def test_qfq_complete_series_not_degraded():
    adjustment = _adj_rows([("2026-07-14", 1.1), ("2026-07-15", 1.1)])
    rows, meta = complete_qfq_rows(adjustment)
    assert len(rows) == 2 and meta["degraded"] is False  # 追平后文案不固化常态
