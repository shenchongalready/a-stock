from __future__ import annotations

import hashlib
import json
from datetime import date
from typing import Any

from fastapi.encoders import jsonable_encoder

from src.config import scoring_constants as scoring
from src.infrastructure.cache import cache_key
from src.infrastructure.success_singleflight_cache import load_success_singleflight
from src.services.ops.announcement_parser_service import backfill_announcement_insights
from src.services.account import account_workspace_service
from src.services.factor.factor_snapshot_document_service import (
    FactorSnapshotDocumentReadError,
    enqueue_factor_snapshot_refresh,
    latest_factor_data_date,
    read_latest_factor_snapshot_documents,
)
from src.services.factor.factor_service import backfill_missing_factor_data, compute_factor_snapshot
from src.services.stock.research_conclusion_service import stock_research_conclusions
from src.services.stock.stock_data_quality_service import stock_data_quality
from src.services.report.stock_report_input_service import stock_report_input_snapshot
from src.services.ops.watchlist_service import list_watchlist_ts_codes


REQUIRED_QUALITY_KEYS = {
    "daily_quotes",
    "daily_basic",
    "adj_factors",
    "financial_indicators",
    "income_statements",
    "balance_sheets",
    "cashflow_statements",
}
READINESS_SCAN_CACHE_TTL_SECONDS = 30


def report_readiness(
    ts_code: str,
    *,
    include_research: bool = True,
    stock_context: dict[str, Any] | None = None,
    light: bool = False,
    market_regime: dict[str, Any] | None = None,
    event_global_context: dict[str, Any] | None = None,
    quality_prefetched: dict[str, Any] | None = None,
    event_stock_stats: dict[str, Any] | None = None,
    factor_snapshot_document: dict[str, Any] | None = None,
    factor_snapshot_pending: bool = False,
) -> dict[str, Any]:
    code = ts_code.upper()
    # task#14:quality/factors 各算一次,传入 stock_report_input_snapshot 复用 → 消其内部对 stock_data_quality
    # / compute_factor_snapshot 的重复调用（此前每次 report_readiness 各调 2 次）。GET scan 直接注入
    # factor snapshot document；显式 repair/兼容调用未注入文档时才进入实时 compute。
    # DP-P0-1(2026-07-17):①readiness 径恒 persist=False——GET(单股/scan)零写零 WAL(原
    # 默认 persist=True=每次 GET upsert 快照·30 股≈300 upsert·只读环境 500);快照物化归
    # POST repair/异步任务。quality_prefetched 由 scan 批量读取；其他可选上下文只服务 repair/兼容径。
    quality = stock_data_quality(code, prefetched=quality_prefetched)
    if factor_snapshot_pending:
        factors: dict[str, Any] = {}
    elif factor_snapshot_document is not None:
        factors = factor_snapshot_document
    else:
        # 显式 POST repair 保留实时 before/after；GET 调用方必须传快照或 pending，严禁落到此径。
        factors = compute_factor_snapshot(
            code,
            include_external=False,
            stock_context=stock_context,
            persist=False,
            market_regime=market_regime,
            event_global_context=event_global_context,
            event_stock_stats=event_stock_stats,
        )
    # task#14 修D:readiness 判定(blocking/grade/score/recommended_actions)**不读 inputs**——只 current_price/
    # quote_time 这俩展示字段读它。light=True 跳过 stock_report_input_snapshot 的单股重服务/外呼扇出
    # (valuation/valuation_percentile/technical/factor_history/realtime_quote),current_price/quote_time 从
    # stock_context 最新 daily_quote close 派生(收盘 as-of、非实时;context 缺→None)。FE-HANDOFF-032:前端据
    # quote_time 标"收盘价 as-of"、不冒充实时价。单股端点 light=False 行为完全不变。
    if light:
        current_price, quote_time = _quote_from_context(stock_context)
    else:
        inputs = stock_report_input_snapshot(
            code, include_research=False, data_quality={"ok": True, "data": quality}, factors={"ok": True, "data": factors},
        )
        current_price = (inputs.get("summary") or {}).get("current_price")
        quote_time = (inputs.get("summary") or {}).get("quote_time")
    research = stock_research_conclusions(code, days=365) if include_research else None

    blocking: list[dict[str, Any]] = []
    warnings: list[dict[str, Any]] = []
    actions: list[dict[str, Any]] = []

    for item in quality.get("items") or []:
        status = item.get("status")
        key = item.get("key")
        target = blocking if status == "FAIL" and key in REQUIRED_QUALITY_KEYS else warnings
        if status in {"FAIL", "WARN"}:
            target.append({
                "kind": "data_quality",
                "key": key,
                "label": item.get("label"),
                "status": status,
                "reason": item.get("reason"),
            })

    missing_factors = list(((factors.get("summary") or {}).get("missing") or []))
    if missing_factors:
        warnings.append({
            "kind": "factor",
            "key": "missing_factors",
            "label": "缺失因子",
            "status": "WARN",
            "reason": "报告因子输入不完整，会降低仓位建议和 LLM 结论可信度。",
            "items": missing_factors,
        })

    event_samples = int(((research or {}).get("event_research") or {}).get("samples") or 0)
    if include_research and event_samples < 5:
        warnings.append({
            "kind": "event_research",
            "key": "event_samples",
            "label": "事件样本不足",
            "status": "WARN",
            "reason": "该股近一年事件验证样本少，事件结论只能作弱参考。",
            "samples": event_samples,
        })

    actions.extend(_quality_actions(quality))
    if missing_factors:
        actions.append({
            "action": "backfill_missing_factors",
            "label": "补齐缺失因子源数据",
            "reason": "自动同步财务、行情、复权因子等因子依赖表。",
        })
    if any(item.get("key") == "announcement_insights" for item in quality.get("recommended_actions") or []):
        actions.append({
            "action": "backfill_announcement_insights",
            "label": "解析公告洞察",
            "reason": "把已入库 cninfo 公告解析成摘要、关键指标和风险点。",
        })

    computed_score = _readiness_score(
        quality, blocking, warnings, missing_factors, event_samples if include_research else None
    )
    score = None if factor_snapshot_pending else computed_score
    # DP-P0-1 契约④:coverage summary 未物化的股 → 顶层 status=pending(不装 FAIL·异步刷新
    # 后重查);无 pending=ready(additive·CONTRACT-FINAL 已登)
    pending_keys = list((quality.get("summary") or {}).get("pending_keys") or [])
    return {
        "ts_code": code,
        "generated_at": date.today().isoformat(),
        "status": "pending" if factor_snapshot_pending or pending_keys else "ready",
        "score": score,
        "grade": "PENDING" if factor_snapshot_pending else _grade(computed_score, blocking),
        "can_generate": False if factor_snapshot_pending else not blocking,
        "blocking": blocking,
        "warnings": warnings,
        "recommended_actions": _dedupe_actions(actions),
        "summary": {
            "data_quality_grade": quality.get("grade"),
            "data_quality_score": quality.get("score"),
            "current_price": current_price,
            "quote_time": quote_time,
            "composite_score": factors.get("composite_score"),
            "missing_factors": missing_factors,
            "event_samples": event_samples if include_research else None,
        },
        "data_quality": quality,
    }


def report_readiness_from_snapshot(ts_code: str, *, include_research: bool = True) -> dict[str, Any]:
    """GET-only 单股读径：快照 miss/读失败均 pending，绝不回退实时 factor compute。"""
    code = ts_code.upper()
    read_failed = False
    try:
        rows = read_latest_factor_snapshot_documents([code], strict=True)
    except FactorSnapshotDocumentReadError:
        rows = {}
        read_failed = True
    document = _readiness_factor_document(rows.get(code))
    if document is None and not read_failed:
        _safe_enqueue_factor_snapshot_refresh(code, _safe_latest_factor_data_date())
    return report_readiness(
        code,
        include_research=include_research,
        factor_snapshot_document=document,
        factor_snapshot_pending=document is None,
    )


def _readiness_factor_document(row: dict[str, Any] | None) -> dict[str, Any] | None:
    """Return a structurally complete readiness factor document; malformed rows are honest misses."""
    document = (row or {}).get("document")
    if not isinstance(document, dict) or "composite_score" not in document:
        return None
    summary = document.get("summary")
    if not isinstance(summary, dict) or "missing" not in summary or not isinstance(summary.get("missing"), list):
        return None
    return document


def _safe_latest_factor_data_date() -> date | None:
    try:
        return latest_factor_data_date()
    except Exception:  # noqa: BLE001 - freshness lookup failure must not turn a GET into 500
        return None


def _safe_enqueue_factor_snapshot_refresh(ts_code: str, target_date: date | None) -> None:
    try:
        enqueue_factor_snapshot_refresh(ts_code, target_date)
    except Exception:  # noqa: BLE001 - next GET retries; pending response remains honest
        import logging

        logging.getLogger(__name__).warning(
            "readiness factor snapshot refresh enqueue failed code=%s", ts_code, exc_info=True
        )


def repair_report_inputs(ts_code: str, *, years: int = 4, include_announcements: bool = True) -> dict[str, Any]:
    code = ts_code.upper()
    before = report_readiness(code, include_research=False)
    actions: list[dict[str, Any]] = []

    missing = list((before.get("summary") or {}).get("missing_factors") or [])
    if missing:
        try:
            actions.append({
                "action": "backfill_missing_factors",
                "ok": True,
                "result": backfill_missing_factor_data(code, years=years),
            })
        except Exception as exc:  # noqa: BLE001
            actions.append({"action": "backfill_missing_factors", "ok": False, "error": str(exc)[:300]})

    action_names = {item.get("action") for item in before.get("recommended_actions") or []}
    if include_announcements and "backfill_announcement_insights" in action_names:
        try:
            actions.append({
                "action": "backfill_announcement_insights",
                "ok": True,
                "result": backfill_announcement_insights(ts_code=code, limit=200),
            })
        except Exception as exc:  # noqa: BLE001
            actions.append({"action": "backfill_announcement_insights", "ok": False, "error": str(exc)[:300]})

    after = report_readiness(code, include_research=True)
    return {
        "ts_code": code,
        "before": before,
        "after": after,
        "actions": actions,
        "improved_score": (after.get("score") or 0) - (before.get("score") or 0),
    }


def scan_report_readiness_targets(
    *,
    family_id: int | None = None,
    user_id: int | None = None,
    account_id: int | None = None,
    portfolio_id: int | None = None,
    ts_codes: list[str] | None = None,
    limit: int = 30,
    repair: bool = False,
) -> dict[str, Any]:
    targets = _target_ts_codes(
        family_id=family_id,
        user_id=user_id,
        account_id=account_id,
        portfolio_id=portfolio_id,
        explicit_ts_codes=ts_codes,
    )[: max(1, min(limit, 200))]
    # GET-only：循环外批量读全 targets 的因子全文档；命中直接供给 readiness，miss 返 pending
    # 并异步刷，严禁逐股 compute。context 只留最新收盘展示，quality 只留数据质量判定。
    # ⚠️ 运维要求：max_locks_per_transaction ≥ 1024 —— 批量查询命中 ts_daily_quotes/basic/adj 等 Timescale 超表,
    #    规划期对所有 chunk 取 AccessShareLock；200 股 × 多超表多 chunk 可能超默认 64 锁上限。
    # DP-P0-1 二次回炉①:分段计时装置(先剖后修·硬要求)——各预取段/循环段耗时恒记一行
    # 结构化日志+进程指标(scan=低频 admin 操作·装置开销 µs 级);真环境 30 股分布归 Codex-DB
    # 三次回炉后 timing 留作真核确认快照读径 30/200 股门。
    import time as _time

    timings: dict[str, float] = {}

    def _timed(stage: str, fn):
        started = _time.perf_counter()
        try:
            return fn()
        finally:
            timings[stage] = round((_time.perf_counter() - started) * 1000, 1)

    def _load_contexts():
        if repair:
            # POST repair 会实时 compute_factor_snapshot，必须保留 daily_basic/财务/
            # 复权等完整上下文；GET 快照径才能只读最新收盘价。
            from src.services.factor.factor_parts.context_batch import load_stock_contexts_batch

            return load_stock_contexts_batch(targets)
        from src.services.market.market_data_service import latest_daily_quote_by_codes

        latest_quotes = latest_daily_quote_by_codes(targets)
        return {code: {"quotes": [row]} for code, row in latest_quotes.items()}

    def _load_quality():
        from src.services.stock.stock_data_quality_service import load_quality_prefetch_batch

        return load_quality_prefetch_batch(targets)

    # context/quality 预取失败各自 graceful；因子文档失败必须区别于真实 miss，禁止 refresh 风暴。
    try:
        contexts = _timed("prefetch_contexts_ms", _load_contexts)
    except Exception:
        contexts = {}
    try:
        quality_prefetch = _timed("prefetch_quality_ms", _load_quality)
    except Exception:
        quality_prefetch = {}
    factor_rows: dict[str, dict[str, Any]] = {}
    factor_target_date: date | None = None
    factor_read_failed = False
    if not repair:
        try:
            factor_rows = _timed(
                "prefetch_factor_documents_ms",
                lambda: read_latest_factor_snapshot_documents(targets, strict=True),
            )
        except FactorSnapshotDocumentReadError:
            factor_read_failed = True
        if not factor_read_failed:
            factor_target_date = _timed("prefetch_factor_data_date_ms", _safe_latest_factor_data_date)
    rows: list[dict[str, Any]] = []
    repaired: list[dict[str, Any]] = []
    loop_started = _time.perf_counter()
    slowest_ms, slowest_code = 0.0, None
    for code in targets:
        # task#14 修D:light=True 跳单股重服务/外呼扇出(scan latency 真因);配合批量 context 派生收盘价。
        stock_started = _time.perf_counter()
        document = None if repair else _readiness_factor_document(factor_rows.get(str(code).upper()))
        factor_pending = not repair and document is None
        if factor_pending and not factor_read_failed:
            _safe_enqueue_factor_snapshot_refresh(code, factor_target_date)
        readiness = report_readiness(
            code,
            include_research=False,
            stock_context=contexts.get(str(code).upper()),
            light=True,
            quality_prefetched=quality_prefetch.get(str(code).upper()),
            factor_snapshot_document=document,
            factor_snapshot_pending=factor_pending,
        )
        stock_ms = (_time.perf_counter() - stock_started) * 1000
        if stock_ms > slowest_ms:
            slowest_ms, slowest_code = stock_ms, code
        rows.append(readiness)
        if repair and readiness.get("recommended_actions"):
            repaired.append(repair_report_inputs(code, include_announcements=True))
    timings["loop_total_ms"] = round((_time.perf_counter() - loop_started) * 1000, 1)
    timings["loop_avg_per_stock_ms"] = round(timings["loop_total_ms"] / len(targets), 1) if targets else 0.0
    timings["loop_slowest_ms"] = round(slowest_ms, 1)
    _enqueue_pending_refresh([
        row["ts_code"]
        for row in rows
        if ((row.get("data_quality") or {}).get("summary") or {}).get("pending_keys")
    ])
    _log_scan_timings(len(targets), timings, slowest_code)
    return {
        "target_count": len(targets),
        "targets": targets,
        "repair": repair,
        "summary": _scan_summary(rows),
        # 二次回炉②体积门:items 改摘要投影(200 股 812KB→目标 <100KB·完整 detail 走单股端点;
        # 契约行+HANDOFF 已登);summary/repair 判定用完整行(投影只影响输出)
        "items": [_readiness_summary_item(row) for row in rows],
        "repaired": repaired,
    }


def cached_report_readiness_scan(
    *,
    user_id: int,
    account_id: int | None,
    ts_codes: list[str] | None,
    limit: int,
) -> dict[str, Any]:
    """Cache only the public GET scan; POST repair keeps the uncached path."""

    normalized_codes = _normalized_scan_codes(ts_codes)
    key = _readiness_scan_cache_key(
        user_id=user_id,
        account_id=account_id,
        ts_codes=normalized_codes,
        limit=limit,
    )

    def produce() -> dict[str, Any]:
        return jsonable_encoder(
            scan_report_readiness_targets(
                user_id=user_id,
                account_id=account_id,
                ts_codes=normalized_codes or None,
                limit=limit,
                repair=False,
            )
        )

    return load_success_singleflight(
        key,
        produce,
        ttl_seconds=READINESS_SCAN_CACHE_TTL_SECONDS,
    )


def _normalized_scan_codes(ts_codes: list[str] | None) -> list[str]:
    normalized: list[str] = []
    seen: set[str] = set()
    for raw in ts_codes or []:
        code = str(raw or "").strip().upper()
        if code and code not in seen:
            seen.add(code)
            normalized.append(code)
    return normalized


def _readiness_scan_cache_key(
    *,
    user_id: int,
    account_id: int | None,
    ts_codes: list[str],
    limit: int,
) -> str:
    canonical = {
        "user_id": int(user_id),
        "account_id": int(account_id) if account_id is not None else None,
        "ts_codes": ts_codes,
        "limit": int(limit),
    }
    digest = hashlib.sha256(
        json.dumps(canonical, ensure_ascii=True, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()
    return cache_key("report_readiness_scan", "v1", digest)


def _readiness_summary_item(row: dict[str, Any]) -> dict[str, Any]:
    """scan 列表摘要投影(体积门):保判定字段+键列表(何事阻塞/何动作),砍全文明细
    (blocking/warnings 全对象·data_quality 完整 items 10 项×9 键=812KB 主体)。
    完整 detail=GET /analytics/stocks/{ts}/report-readiness(单股端点零变)。"""
    quality_summary = ((row.get("data_quality") or {}).get("summary")) or {}
    return {
        "ts_code": row.get("ts_code"),
        "status": row.get("status"),
        "score": row.get("score"),
        "grade": row.get("grade"),
        "can_generate": row.get("can_generate"),
        "blocking_count": len(row.get("blocking") or []),
        "blocking_keys": [str(b.get("key")) for b in (row.get("blocking") or [])],
        "warning_count": len(row.get("warnings") or []),
        "warning_keys": [str(w.get("key")) for w in (row.get("warnings") or [])],
        "recommended_action_keys": [str(a.get("action")) for a in (row.get("recommended_actions") or [])],
        "data_quality_summary": quality_summary,
    }


def _log_scan_timings(target_count: int, timings: dict[str, float], slowest_code: str | None) -> None:
    """剖析装置输出(观测层异常不伤扫描)。"""
    try:
        import logging

        logging.getLogger(__name__).info(
            "readiness scan timings targets=%s slowest=%s %s",
            target_count,
            slowest_code or "-",
            " ".join(f"{k}={v}" for k, v in timings.items()),
        )
        from src.infrastructure.metrics import get_registry

        registry = get_registry()
        for stage, value in timings.items():
            if stage.endswith("_ms"):
                registry.histogram_observe("readiness_scan_stage_ms", (stage,), float(value))
    except Exception:  # noqa: BLE001
        pass


def _enqueue_pending_refresh(pending_codes: list[str]) -> None:
    """DP-P0-1 ①:pending 股(coverage summary 未物化)异步刷新——GET 绝不当场物化
    (per-code GROUP BY 扫 hypertable=规划期全 chunk 锁·27.6s 同族)。任务=现成
    `data.coverage_summary_refresh`(backfill 队列·off-peak 串行全表·覆盖一切标的);
    幂等=按日+标的集 hash(同日同集不重排;任务本身全量刷=集合变化也被覆盖·与派工
    「幂等按标的集」的差异:任务无标的集参数·加参涉真库刷新语义留裁)。失败不伤扫描结果。"""
    if not pending_codes:
        return
    try:
        import hashlib

        from src.services.data_sync.task_run_creation_service import create_task_run, task_run_should_dispatch
        from src.infrastructure.task_queue import enqueue_task_run

        digest = hashlib.sha256(",".join(sorted(set(pending_codes))).encode("utf-8")).hexdigest()[:16]
        task = create_task_run(
            task_type="data.coverage_summary_refresh",
            payload={"force_refresh": True, "requested_by": "report_readiness_pending", "pending_codes": sorted(set(pending_codes))[:200]},
            idempotency_key=f"readiness-pending-coverage:{date.today().isoformat()}:{digest}",
            max_retries=1,
            timeout_seconds=3600,
        )
        if task_run_should_dispatch(task):
            enqueue_task_run(int(task["id"]))
    except Exception:  # noqa: BLE001 - 入队失败不伤只读扫描(下次 scan 再试)
        import logging

        logging.getLogger(__name__).warning("readiness pending refresh enqueue failed", exc_info=True)


def _target_ts_codes(
    *,
    family_id: int | None,
    user_id: int | None,
    account_id: int | None,
    portfolio_id: int | None,
    explicit_ts_codes: list[str] | None,
) -> list[str]:
    candidates = list(explicit_ts_codes or [])
    if user_id is not None and portfolio_id is None:
        candidates.extend(account_workspace_service.list_position_ts_codes(int(user_id), account_id))
        candidates.extend(list_watchlist_ts_codes(user_id=int(user_id), account_id=account_id))
    elif portfolio_id is not None:
        raise ValueError("legacy portfolio_id report readiness scan is retired; use account_id")
    out: list[str] = []
    seen: set[str] = set()
    for raw in candidates:
        code = str(raw or "").strip().upper()
        if code and code not in seen:
            seen.add(code)
            out.append(code)
    return out


def _quote_from_context(stock_context: dict[str, Any] | None) -> tuple[float | None, str | None]:
    """light 模式 current_price/quote_time:从 stock_context 最新 daily_quote close 派生（收盘 as-of、非实时）。

    ctx['quotes'] 按时间升序（_load_stock_context/批量切片同构）→ 末位最新。close=原始日线收盘（qfq 最新点
    == 原始收盘）。context 缺/无行 → (None, None)。
    """
    quotes = (stock_context or {}).get("quotes") or []
    if not quotes:
        return None, None
    latest = quotes[-1]
    raw = latest.get("close")
    try:
        price = float(raw) if raw is not None else None
    except (TypeError, ValueError):
        price = None
    td = latest.get("trade_date")
    quote_time = td.isoformat() if hasattr(td, "isoformat") else (str(td)[:10] if td else None)
    return price, quote_time


def _quality_actions(quality: dict[str, Any]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for item in quality.get("recommended_actions") or []:
        out.append({
            "action": item.get("action"),
            "label": item.get("label"),
            "reason": item.get("reason"),
            "key": item.get("key"),
        })
    return out


def _dedupe_actions(actions: list[dict[str, Any]]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for item in actions:
        key = str(item.get("action") or item.get("key") or "")
        if key and key not in seen:
            seen.add(key)
            out.append(item)
    return out


def _readiness_score(
    quality: dict[str, Any],
    blocking: list[dict[str, Any]],
    warnings: list[dict[str, Any]],
    missing_factors: list[str],
    event_samples: int | None,
) -> float:
    score = float(quality.get("score") or 0)
    score -= len(blocking) * scoring.REPORT_READINESS_BLOCKING_PENALTY
    score -= min(len(warnings) * scoring.REPORT_READINESS_WARNING_PENALTY, scoring.REPORT_READINESS_WARNING_PENALTY_CAP)
    score -= min(
        len(missing_factors) * scoring.REPORT_READINESS_MISSING_FACTOR_PENALTY,
        scoring.REPORT_READINESS_MISSING_FACTOR_PENALTY_CAP,
    )
    if event_samples is not None and event_samples < scoring.REPORT_READINESS_EVENT_SAMPLE_MIN:
        score -= scoring.REPORT_READINESS_EVENT_SAMPLE_PENALTY
    return round(max(scoring.REPORT_READINESS_SCORE_MIN, min(scoring.REPORT_READINESS_SCORE_MAX, score)), 1)


def _grade(score: float, blocking: list[dict[str, Any]]) -> str:
    if blocking:
        return "BLOCKED"
    if score >= scoring.REPORT_READINESS_READY_CUTOFF:
        return "READY"
    if score >= scoring.REPORT_READINESS_USABLE_CUTOFF:
        return "USABLE"
    if score >= scoring.REPORT_READINESS_WEAK_CUTOFF:
        return "WEAK"
    return "POOR"


def _scan_summary(rows: list[dict[str, Any]]) -> dict[str, Any]:
    grades: dict[str, int] = {}
    for row in rows:
        grade = str(row.get("grade") or "UNKNOWN")
        grades[grade] = grades.get(grade, 0) + 1
    return {
        "count": len(rows),
        "ready": sum(1 for row in rows if row.get("grade") in {"READY", "USABLE"}),
        "blocked": sum(1 for row in rows if row.get("grade") == "BLOCKED"),
        "with_actions": sum(1 for row in rows if row.get("recommended_actions")),
        "grades": grades,
    }
