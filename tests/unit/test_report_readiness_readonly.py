"""DP-P0-1(2026-07-17):报告就绪度扫描转纯读——GET 写 factor snapshot(30 股≈300 upsert·
只读环境 500)+逐股 11 查询 quality 扇出+per-stock regime/event 重复调用+LATERAL 无下界
规划开销(1-1.9s/查)。修:①persist=False+pending 态+异步刷新;②quality 批量预取 9 条+
有界 LATERAL(短缺 code 集回退=严格等价);③regime/event 循环外提。真库计时/零 WAL 归
Codex-DB 真核。无真库无网。"""
from __future__ import annotations

import hashlib
import json
from datetime import date, timedelta

import pytest

import src.services.report.report_readiness_service as rr
import src.services.stock.stock_data_quality_service as quality_mod

pytestmark = pytest.mark.unit

_QUALITY_OK = {
    "ts_code": "600519.SH", "grade": "A", "score": 95.0,
    "summary": {"ok": 10, "warn": 0, "fail": 0, "missing_keys": [], "stale_keys": []},
    "items": [], "recommended_actions": [],
}
_FACTORS = {"composite_score": 72.5, "summary": {"missing": []}}


def _factor_rows(codes: list[str]) -> dict[str, dict]:
    return {
        str(code).upper(): {
            "document": dict(_FACTORS),
            "data_as_of": date(2026, 7, 16),
            "factor_date": date(2026, 7, 16),
        }
        for code in codes
    }


# ─────────────── ① GET 零写:persist=False 恒传 ───────────────
def test_readiness_passes_persist_false(monkeypatch):
    captured: dict = {}
    monkeypatch.setattr(rr, "stock_data_quality", lambda code, prefetched=None: dict(_QUALITY_OK))
    monkeypatch.setattr(rr, "compute_factor_snapshot", lambda code, **kw: captured.update(kw) or dict(_FACTORS))
    monkeypatch.setattr(rr, "stock_research_conclusions", lambda code, days: {"event_research": {"samples": 9}})
    out = rr.report_readiness("600519.SH", include_research=True)
    assert captured["persist"] is False  # ★GET 径零写(单股/scan 同函数=同门)
    assert out["status"] == "ready" and out["can_generate"] is True


def test_single_get_snapshot_matches_live_baseline_and_never_computes(monkeypatch):
    calls = {"compute": 0, "reader": 0}
    monkeypatch.setattr(rr, "stock_data_quality", lambda code, prefetched=None: dict(_QUALITY_OK))
    monkeypatch.setattr(
        rr,
        "compute_factor_snapshot",
        lambda code, **kw: calls.__setitem__("compute", calls["compute"] + 1) or dict(_FACTORS),
    )
    monkeypatch.setattr(
        rr,
        "stock_report_input_snapshot",
        lambda *a, **k: {"summary": {"current_price": 1510.0, "quote_time": "2026-07-16"}},
    )

    # SHA 基线对拍：先用原判定内核的 live 供给形生成 baseline。
    live = rr.report_readiness("600519.SH", include_research=False)
    assert calls["compute"] == 1

    def fake_reader(codes, *, strict):
        calls["reader"] += 1
        assert codes == ["600519.SH"] and strict is True
        return _factor_rows(codes)

    monkeypatch.setattr(rr, "read_latest_factor_snapshot_documents", fake_reader)
    via_snapshot = rr.report_readiness_from_snapshot("600519.sh", include_research=False)
    assert calls == {"compute": 1, "reader": 1}  # GET 本身 compute=0
    live_sha = hashlib.sha256(json.dumps(live, ensure_ascii=False, sort_keys=True).encode()).hexdigest()
    snapshot_sha = hashlib.sha256(json.dumps(via_snapshot, ensure_ascii=False, sort_keys=True).encode()).hexdigest()
    assert snapshot_sha == live_sha and via_snapshot == live


@pytest.mark.parametrize(
    "row",
    [
        None,
        {"document": {"summary": {"missing": []}}},  # 缺 composite_score
        {"document": {"composite_score": 72.5, "summary": {}}},  # 缺 summary.missing
    ],
)
def test_single_get_snapshot_miss_or_malformed_is_pending_and_enqueues(monkeypatch, row):
    monkeypatch.setattr(rr, "stock_data_quality", lambda code, prefetched=None: dict(_QUALITY_OK))
    monkeypatch.setattr(rr, "stock_report_input_snapshot", lambda *a, **k: {"summary": {}})
    monkeypatch.setattr(
        rr,
        "compute_factor_snapshot",
        lambda *a, **k: pytest.fail("GET snapshot miss 严禁回退 compute_factor_snapshot"),
    )
    monkeypatch.setattr(
        rr,
        "read_latest_factor_snapshot_documents",
        lambda codes, *, strict: {"600519.SH": row} if row is not None else {},
    )
    monkeypatch.setattr(rr, "latest_factor_data_date", lambda: date(2026, 7, 16))
    enqueued: list[tuple[str, date | None]] = []
    monkeypatch.setattr(rr, "enqueue_factor_snapshot_refresh", lambda code, target: enqueued.append((code, target)))

    out = rr.report_readiness_from_snapshot("600519.SH", include_research=False)
    assert (out["status"], out["score"], out["grade"], out["can_generate"]) == (
        "pending", None, "PENDING", False
    )
    assert out["summary"]["composite_score"] is None
    assert enqueued == [("600519.SH", date(2026, 7, 16))]


def test_repair_keeps_live_factor_compute_for_before_after(monkeypatch):
    calls = {"compute": 0}
    monkeypatch.setattr(rr, "stock_data_quality", lambda code, prefetched=None: dict(_QUALITY_OK))
    monkeypatch.setattr(
        rr,
        "compute_factor_snapshot",
        lambda code, **kw: calls.__setitem__("compute", calls["compute"] + 1) or dict(_FACTORS),
    )
    monkeypatch.setattr(rr, "stock_report_input_snapshot", lambda *a, **k: {"summary": {}})
    monkeypatch.setattr(rr, "stock_research_conclusions", lambda code, days: {"event_research": {"samples": 9}})
    out = rr.repair_report_inputs("600519.SH")
    assert calls["compute"] == 2  # before/after 均为同轮实时值，improved_score 不失真
    assert out["before"]["score"] == out["after"]["score"]


def test_scan_zero_write_and_hoisted_context(monkeypatch):
    captured: dict = {"readiness_kwargs": [], "sqls": []}
    monkeypatch.setattr(rr, "_target_ts_codes", lambda **kw: ["600519.SH", "000001.SZ"])
    monkeypatch.setattr(
        "src.services.market.market_data_service.latest_daily_quote_by_codes",
        lambda codes: {c: {"ts_code": c, "trade_date": date(2026, 7, 16), "close": 10.0} for c in codes},
    )
    monkeypatch.setattr(
        "src.services.stock.stock_data_quality_service.load_quality_prefetch_batch",
        lambda codes: {c: {"metadata": {}, "coverage_rows": {}, "aggregate_rows": {}} for c in codes},
    )
    monkeypatch.setattr(rr, "read_latest_factor_snapshot_documents", lambda codes, *, strict: _factor_rows(codes))
    monkeypatch.setattr(rr, "latest_factor_data_date", lambda: date(2026, 7, 16))

    def fake_readiness(code, **kw):
        captured["readiness_kwargs"].append(kw)
        return {"ts_code": code, "status": "ready", "grade": "READY", "recommended_actions": []}

    monkeypatch.setattr(rr, "report_readiness", fake_readiness)
    out = rr.scan_report_readiness_targets(user_id=1, limit=2)
    assert out["target_count"] == 2
    for kw in captured["readiness_kwargs"]:
        # 快照径只保留 context/quality；regime/event 全局预取已删。
        assert kw["quality_prefetched"] is not None and kw["light"] is True
        assert kw["factor_snapshot_document"] == _FACTORS
        assert kw["factor_snapshot_pending"] is False


# ─────────────── ② 有界 LATERAL:窄窗+短缺回退(严格等价) ───────────────
def test_bounded_lateral_carries_literal_start_and_falls_back(monkeypatch):
    import src.services.factor.factor_parts.context_batch as cb

    calls: list[tuple[str, dict]] = []

    def fake_fetch(sql, params):
        calls.append((sql, params))
        if ":start_date" in sql:
            # 窄窗:600519 足量(1 行·limit=1)·000002 空(超长停牌形)
            return [{"ts_code": "600519.SH", "trade_date": date(2026, 7, 16), "close": 1}]
        return [{"ts_code": "000002.SZ", "trade_date": date(2024, 1, 1), "close": 2}]

    monkeypatch.setattr(cb, "fetch_all", fake_fetch)
    out = cb._bounded_lateral_fetch("SELECT x{bound}", ["600519.SH", "000002.SZ"], 1)
    assert isinstance(calls[0][1]["start_date"], date)  # ★应用层字面日期参(chunk 排除)
    assert "CURRENT_DATE" not in calls[0][0]
    assert calls[1][1]["codes"] == ["000002.SZ"]  # ★仅短缺 code 集回退无界(严格等价·足量股不重查)
    assert out["600519.SH"][0]["close"] == 1 and out["000002.SZ"][0]["close"] == 2


def test_three_market_laterals_bounded(monkeypatch):
    import src.services.factor.factor_parts.context_batch as cb

    sqls: list[str] = []
    monkeypatch.setattr(cb, "fetch_all", lambda sql, params: sqls.append(sql) or [
        {"ts_code": "600519.SH", "trade_date": date(2026, 7, 16)} for _ in range(500)
    ])
    cb._batch_daily_quotes(["600519.SH"])
    cb._batch_daily_basic(["600519.SH"])
    cb._batch_adj_factors(["600519.SH"])
    assert len(sqls) == 3 and all("daily.trade_date >= :start_date" in s for s in sqls)


# ─────────────── ② quality 批量预取:9 条批量+注入零查 ───────────────
def test_quality_prefetch_batch_is_nine_queries(monkeypatch):
    sqls: list[str] = []
    monkeypatch.setattr(
        "src.infrastructure.postgres.fetch_all",
        lambda sql, params=None: sqls.append(" ".join(sql.split())) or [],
    )
    monkeypatch.setattr(
        "src.services.stock.stock_metadata_service.get_stock_metadata_map",
        lambda codes: {},
    )
    out = quality_mod.load_quality_prefetch_batch(["600519.SH", "000001.SZ"])
    assert len(sqls) == 8  # coverage 1 + 财务 4 + news 1 + event 1 + announcement 1(metadata 走既有批量)
    assert all("GROUP BY" in s or "data_coverage_summary" in s for s in sqls)
    assert set(out) == {"000001.SZ", "600519.SH"}


def test_quality_with_prefetched_runs_zero_queries(monkeypatch):
    monkeypatch.setattr(quality_mod, "get_stock_metadata", lambda code: pytest.fail("prefetched 注入不许再查 metadata"))
    monkeypatch.setattr(quality_mod, "read_coverage_summary", lambda t, c: pytest.fail("prefetched 注入不许再查 summary"))
    monkeypatch.setattr(quality_mod, "session_scope", lambda: pytest.fail("prefetched 注入不许开 session"))
    today = date.today()
    prefetched = {
        "metadata": {"name": "贵州茅台", "industry": "白酒"},
        "coverage_rows": {
            t: {"row_count": 100, "earliest": today - timedelta(days=900), "latest": today, "updated_at": today}
            for t in ("ts_daily_quotes", "ts_daily_basic", "ts_adj_factors")
        },
        "aggregate_rows": {
            k: {"row_count": 8, "earliest": today - timedelta(days=900), "latest": today}
            for k in ("financial_indicators", "income_statements", "balance_sheets", "cashflow_statements",
                      "news_events", "event_stock_impacts", "announcement_insights")
        },
    }
    out = quality_mod.stock_data_quality("600519.SH", prefetched=prefetched)
    assert out["name"] == "贵州茅台" and out["grade"] in {"A", "B"}
    assert "pending_keys" not in out["summary"]  # 全命中=无 pending 不背键


# ─────────────── ①契约:pending 态+异步刷新入队 ───────────────
def _pending_prefetched():
    today = date.today()
    return {
        "metadata": {},
        "coverage_rows": {"ts_daily_quotes": {"row_count": 100, "earliest": today, "latest": today, "updated_at": today}},
        # ts_daily_basic/ts_adj_factors 摘要缺=未物化(缓存 miss)
        "aggregate_rows": {
            k: {"row_count": 8, "earliest": today, "latest": today}
            for k in ("financial_indicators", "income_statements", "balance_sheets", "cashflow_statements",
                      "news_events", "event_stock_impacts", "announcement_insights")
        },
    }


def test_coverage_miss_is_pending_not_fail():
    out = quality_mod.stock_data_quality("600519.SH", prefetched=_pending_prefetched())
    items = {item["key"]: item for item in out["items"]}
    assert items["daily_basic"]["status"] == "PENDING" and "缓存缺" in items["daily_basic"]["reason"]
    assert items["adj_factors"]["status"] == "PENDING"
    assert items["daily_quotes"]["status"] == "OK"  # 有摘要行的照常判
    assert set(out["summary"]["pending_keys"]) == {"daily_basic", "adj_factors"}
    assert "daily_basic" not in out["summary"]["missing_keys"]  # ★不再假 FAIL(缓存缺≠数据缺)


def test_readiness_pending_status_and_enqueue(monkeypatch):
    pending_quality = quality_mod.stock_data_quality("600519.SH", prefetched=_pending_prefetched())
    monkeypatch.setattr(rr, "stock_data_quality", lambda code, prefetched=None: pending_quality)
    monkeypatch.setattr(rr, "compute_factor_snapshot", lambda code, **kw: dict(_FACTORS))
    out = rr.report_readiness("600519.SH", include_research=False, light=True)
    assert out["status"] == "pending"  # ★契约④:pending 顶层态(前端轮询·撤超时重试)
    # PENDING 项不进 blocking(can_generate 不受缓存缺失误伤)
    assert all(b.get("key") not in {"daily_basic", "adj_factors"} for b in out["blocking"])

    captured: dict = {}

    class FakeTask(dict):
        created = True

    monkeypatch.setattr(
        "src.services.data_sync.task_run_creation_service.create_task_run",
        lambda **kw: captured.update(kw) or FakeTask({"id": 5, "status": "queued"}),
    )
    monkeypatch.setattr(
        "src.services.data_sync.task_run_creation_service.task_run_should_dispatch", lambda t: True
    )
    monkeypatch.setattr("src.infrastructure.task_queue.enqueue_task_run", lambda tid: captured.update(dispatched=tid))
    rr._enqueue_pending_refresh(["600519.SH", "000001.SZ", "600519.SH"])
    assert captured["task_type"] == "data.coverage_summary_refresh"
    assert captured["idempotency_key"].startswith("readiness-pending-coverage:")  # 按日+标的集 hash
    assert captured["payload"]["pending_codes"] == ["000001.SZ", "600519.SH"]  # 去重排序
    assert captured["dispatched"] == 5

    rr._enqueue_pending_refresh([])  # 空集零入队(不炸)


# ─────────────── 等价对拍(有缓存态):prefetched vs 单股径同数据同输出 ───────────────
def test_quality_prefetched_equals_single_stock_path(monkeypatch):
    today = date.today()
    cov_row = {"row_count": 100, "earliest": today - timedelta(days=900), "latest": today, "updated_at": today}
    agg_row = {"row_count": 8, "earliest": today - timedelta(days=900), "latest": today}
    prefetched = {
        "metadata": {"name": "贵州茅台", "industry": "白酒"},
        "coverage_rows": {t: dict(cov_row) for t in ("ts_daily_quotes", "ts_daily_basic", "ts_adj_factors")},
        "aggregate_rows": {k: dict(agg_row) for k in quality_mod._AGGREGATE_DISPLAY_TABLE},
    }
    via_prefetch = quality_mod.stock_data_quality("600519.SH", prefetched=prefetched)

    # 单股径:同数据从原查询面喂入
    monkeypatch.setattr(quality_mod, "get_stock_metadata", lambda code: {"name": "贵州茅台", "industry": "白酒"})
    monkeypatch.setattr(quality_mod, "read_coverage_summary", lambda t, c: dict(cov_row))

    class FakeSession:
        def execute(self, *a, **k):
            class R:
                def mappings(self):
                    return self

                def one(self):
                    return dict(agg_row)

            return R()

    from contextlib import contextmanager

    @contextmanager
    def fake_scope():
        yield FakeSession()

    monkeypatch.setattr(quality_mod, "session_scope", fake_scope)
    via_single = quality_mod.stock_data_quality("600519.SH")
    via_prefetch.pop("generated_at"), via_single.pop("generated_at")  # 时间戳除外
    assert via_prefetch == via_single  # ★同数据逐键相等(批量预取=纯供给面·口径零变)
