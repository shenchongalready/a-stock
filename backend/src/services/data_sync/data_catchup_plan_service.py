from __future__ import annotations

import hashlib
from datetime import date, datetime, timedelta, timezone
from typing import Any

from src.infrastructure.postgres import fetch_one, fetch_val
from src.services.ops import config_service
from src.services.data_sync.data_incremental_schedule_service import latest_dataset_dates
from src.services.factor.factor_validation_refresh_service import (
    _REFRESH_HORIZON_DAYS,
    _REFRESH_WINDOW_DAYS,
)
from src.services.fundamental.fundamental_incremental_service import list_fundamental_incremental_targets
from src.services.stock.research_conclusion_service import (
    DEFAULT_FACTORS,
    _CACHE_MIN_SAMPLES,
    _CACHE_QUANTILES,
)


MARKET_DATASETS = ("daily", "daily_basic", "fund_daily")
MARKET_ENRICHMENT_DATASETS = ("adj_factors", "stk_limit", "stock_fund_flow_daily")
ALL_MARKET_DATASETS = (*MARKET_DATASETS, *MARKET_ENRICHMENT_DATASETS)
_COVERAGE_SUMMARY_TABLES = ("ts_daily_quotes", "ts_daily_basic", "ts_adj_factors")
_EVENT_STUDY_WINDOW_DAYS = 365
_PENDING_EVENT_LIMIT = 5000


def build_data_catchup_plan(
    *,
    now: datetime | None = None,
    max_market_days_back: int = 60,
    max_symbols: int = 300,
    include_news: bool = True,
    include_fundamentals: bool = True,
    include_followups: bool = True,
    exchange: str = "SSE",
) -> dict[str, Any]:
    current = now or datetime.now()
    target = _latest_open_trade_date(current.date(), exchange=exchange)
    all_latest = latest_dataset_dates(ALL_MARKET_DATASETS)
    market_latest = {key: all_latest.get(key) for key in MARKET_DATASETS}
    enrichment_latest = {key: all_latest.get(key) for key in MARKET_ENRICHMENT_DATASETS}
    actions: list[dict[str, Any]] = []
    sequence = 10

    market_action = _market_incremental_action(
        sequence=sequence,
        target=target,
        latest=market_latest,
        max_market_days_back=max_market_days_back,
    )
    if market_action:
        actions.append(market_action)
        sequence += 10

    market_ready = target is not None and all(value is not None and value >= target for value in market_latest.values())
    if include_news:
        news_action = _news_provider_catchup_action(sequence=sequence, target=target, max_symbols=max_symbols)
        if news_action:
            actions.append(news_action)
            sequence += 10

    if include_followups:
        local_enrichment_target = _local_enrichment_target(
            current=current,
            target=target,
            market_latest=market_latest,
        )
        enrichment_action = _market_enrichment_action(
            sequence=sequence,
            target=local_enrichment_target,
            latest=enrichment_latest,
            max_market_days_back=max_market_days_back,
        )
        if enrichment_action:
            actions.append(enrichment_action)
            sequence += 10
        announcement_action = _announcement_catchup_action(sequence=sequence)
        if announcement_action:
            actions.append(announcement_action)
            sequence += 10
        # The public plan remains a candidate (and preserves explicit action-ID
        # selection).  The runner defers these entries when a selected core write
        # can move their target, then rebuilds them from final database boundaries.
        for followup in build_canonical_followup_actions(
            latest=all_latest,
            max_symbols=max_symbols,
            sequence=sequence,
        ):
            actions.append(followup)
            sequence += 10

    if include_fundamentals and config_service.is_system_tushare_configured():
        fundamental_action = _fundamental_catchup_action(sequence=sequence, max_symbols=max_symbols)
        if fundamental_action:
            actions.append(fundamental_action)

    action_counts: dict[str, int] = {}
    for action in actions:
        key = str(action.get("readiness") or "unknown")
        action_counts[key] = action_counts.get(key, 0) + 1

    signature = _plan_signature(actions)
    return {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "kind": "data_catchup_plan",
        "status": "ready" if actions else "no_action_needed",
        "target_trade_date": _date_str(target),
        "market_latest": {key: _date_str(value) for key, value in market_latest.items()},
        "market_enrichment_latest": {key: _date_str(value) for key, value in enrichment_latest.items()},
        "market_ready": bool(market_ready),
        "max_market_days_back": int(max_market_days_back),
        "max_symbols": int(max_symbols),
        "action_counts": action_counts,
        "actions": actions,
        "idempotency_key": f"data-catchup:once:{_date_str(target) or current.date().isoformat()}:{signature}",
        "notes": [
            "Catch-up uses current database boundaries to derive windows; market days_back is not a fixed scheduler constant.",
            "Historical first-time backfill remains DATA-SCHED-001/data.historical_backfill_once; catch-up is for missed recent incrementals after downtime.",
        ],
    }


def _market_incremental_action(
    *,
    sequence: int,
    target: date | None,
    latest: dict[str, date | None],
    max_market_days_back: int,
) -> dict[str, Any] | None:
    if target is None:
        return None
    missing = [key for key in MARKET_DATASETS if latest.get(key) is None or latest[key] < target]
    if not missing:
        return None
    known_latest = [latest[key] for key in missing if latest.get(key) is not None]
    if known_latest:
        start = min(known_latest) + timedelta(days=1)
    else:
        start = target - timedelta(days=max(1, min(int(max_market_days_back), 60)) - 1)
    days_back = max(1, (target - start).days + 2)
    days_back = min(days_back, max(1, min(int(max_market_days_back), 60)))
    return _action(
        sequence=sequence,
        action_id="market_incremental_catchup",
        title="补齐遗漏的盘后行情增量",
        task_type="market.incremental_sync",
        payload={
            "days_back": days_back,
            "datasets": missing,
            "end_date": target.isoformat(),
        },
        idempotency_key=f"data-catchup:market-incremental:{target.isoformat()}:{','.join(missing)}:{days_back}",
        reason="本地日线/每日指标/ETF 日线最新日期落后于最新开市交易日。",
        dependencies=(),
        estimated_units=len(missing) * days_back,
        notes=(f"days_back={days_back} is derived from latest local dataset date and target trade date.",),
    )


def _market_enrichment_action(
    *,
    sequence: int,
    target: date | None,
    latest: dict[str, date | None],
    max_market_days_back: int,
) -> dict[str, Any] | None:
    if target is None:
        return None
    missing = [key for key in MARKET_ENRICHMENT_DATASETS if latest.get(key) is None or latest[key] < target]
    if not missing:
        return None
    known_latest = [latest[key] for key in missing if latest.get(key) is not None]
    start = (min(known_latest) + timedelta(days=1)) if known_latest else target
    days_back = max(1, (target - start).days + 2)
    days_back = min(days_back, max(1, min(int(max_market_days_back), 60)))
    return _action(
        sequence=sequence,
        action_id="market_enrichment_catchup",
        title="补齐复权因子和日级资金流盘后增量",
        task_type="market.incremental_sync",
        payload={
            "days_back": days_back,
            "datasets": missing,
            "end_date": target.isoformat(),
        },
        idempotency_key=f"data-catchup:market-enrichment:{target.isoformat()}:{','.join(missing)}:{days_back}",
        reason="本地复权因子或日级资金流最新日期落后于已入库的最新日线/每日指标。",
        dependencies=("daily", "daily_basic"),
        estimated_units=len(missing) * days_back,
        notes=("Uses by-trade-date full-market Tushare APIs, not per-symbol historical backfill.",),
    )


def build_enrichment_followup_action(
    *,
    max_market_days_back: int = 60,
    sequence: int = 990,
    latest: dict[str, date | None] | None = None,
) -> dict[str, Any] | None:
    """ADJ-T0 ③(2026-07-15 裁定):catchup **执行侧**在核心行情推进后重算 enrichment 缺口
    ——修静态漏第二阶段:入队/执行开始时算的 plan,在 `market_incremental_catchup` 推进
    daily 后已过时(07-14 实证:worker 04:20 跑·plan 按推进前边界算·enrichment 缺口不自愈)。
    end_date 跟核心行情**终态**(重读 min(daily, daily_basic));无缺口返回 None 零动作。"""
    boundaries = latest if latest is not None else latest_dataset_dates(ALL_MARKET_DATASETS)
    market_latest = {key: boundaries.get(key) for key in ("daily", "daily_basic")}
    values = [value for value in market_latest.values() if isinstance(value, date)]
    target = min(values) if len(values) == 2 else None
    return _market_enrichment_action(
        sequence=sequence,
        target=target,
        latest={key: boundaries.get(key) for key in MARKET_ENRICHMENT_DATASETS},
        max_market_days_back=max_market_days_back,
    )


def _local_enrichment_target(
    *,
    current: datetime,
    target: date | None,
    market_latest: dict[str, date | None],
) -> date | None:
    local_values = [market_latest.get("daily"), market_latest.get("daily_basic")]
    if not all(isinstance(value, date) for value in local_values):
        return None
    local_target = min(value for value in local_values if isinstance(value, date))
    if target is not None and local_target >= target:
        return target
    if target is not None and current.hour >= 20:
        return target
    return local_target


def _news_provider_catchup_action(*, sequence: int, target: date | None, max_symbols: int) -> dict[str, Any] | None:
    if target is None:
        return None
    latest = _scalar_date(
        """
        SELECT MAX(COALESCE(published_at, created_at))::date
        FROM news_articles
        WHERE source IN ('cninfo', 'gdelt')
        """
    )
    if latest is not None and latest >= target:
        return None
    start = (latest + timedelta(days=1)) if latest else max(target - timedelta(days=7), date(2000, 1, 1))
    if start > target:
        return None
    window_days = max(1, min((target - start).days + 1, 14))
    return _action(
        sequence=sequence,
        action_id="news_provider_recent_catchup",
        title="补齐可回放新闻源近期缺口",
        task_type="news.provider_backfill",
        payload={
            "start_date": start.isoformat(),
            "end_date": target.isoformat(),
            "sources": ["cninfo", "gdelt"],
            "max_symbols": min(int(max_symbols), 300),
            "limit_per_source": 50,
            "window_days": window_days,
            "workers": None,
        },
        idempotency_key=f"data-catchup:news-provider:{start.isoformat()}:{target.isoformat()}",
        reason="CNINFO/GDELT 最新入库日期落后于最新交易日，需要用可回放 provider 补最近缺口。",
        dependencies=("stock_metadata",),
        estimated_units=None,
    )


def _announcement_catchup_action(*, sequence: int) -> dict[str, Any] | None:
    pending = _scalar_int(
        """
        SELECT COUNT(*)
        FROM news_articles a
        LEFT JOIN announcement_insights ins ON ins.news_id = a.id
        WHERE a.source = 'cninfo'
          AND ins.id IS NULL
          AND COALESCE(a.source_status, 'ACTIVE') <> 'RETRACTED'
        """
    )
    if pending <= 0:
        return None
    limit = min(max(pending, 1), 5000)
    return _action(
        sequence=sequence,
        action_id="announcement_insights_catchup",
        title="解析未处理 CNINFO 公告",
        task_type="announcement.insights_backfill",
        payload={"ts_code": None, "limit": limit},
        idempotency_key=f"data-catchup:announcement-insights:{pending}",
        reason=f"发现 {pending} 条 CNINFO 公告尚未生成 announcement_insights。",
        dependencies=("news_articles",),
        estimated_units=pending,
    )


def _factor_snapshot_catchup_action(
    *,
    sequence: int,
    target: date | None,
    max_symbols: int,
    readiness: dict[str, Any] | None = None,
) -> dict[str, Any] | None:
    if target is None:
        return None
    state = readiness if readiness is not None else _canonical_pipeline_readiness(
        research_target=target,
        event_target=target,
    )
    if bool(state.get("research_ready")):
        return None
    missing = list(state.get("research_missing") or ["readiness_unknown"])
    return _action(
        sequence=sequence,
        action_id="factor_snapshot_catchup",
        title="补齐最新交易日研究快照链",
        task_type="market.research_snapshot_pipeline",
        payload={
            "factor_snapshot": {
                "start_date": target.isoformat(),
                "end_date": target.isoformat(),
                "max_symbols": int(max_symbols),
                "include_external": False,
                "workers": None,
            },
            "market_regime_snapshot": {"force_refresh": True},
            "data_coverage_snapshot": {"force_refresh": True},
            "data_coverage_summary": {"force_refresh": True},
            "daily_returns": {"force_refresh": True},
            "factor_validation": {"force_refresh": True},
        },
        idempotency_key=f"data-catchup:research-snapshot-pipeline:{target.isoformat()}",
        reason=f"研究快照链存在缺失或过期产物：{','.join(missing)}。",
        dependencies=("daily_quotes", "daily_basic", "adj_factors"),
        estimated_units=int(max_symbols),
        notes=("Compatibility action ID now executes the canonical six-step research pipeline.",),
    )


def _event_validation_catchup_action(
    *,
    sequence: int,
    target: date | None,
    readiness: dict[str, Any] | None = None,
) -> dict[str, Any] | None:
    if target is None:
        return None
    state = readiness if readiness is not None else _canonical_pipeline_readiness(
        research_target=target,
        event_target=target,
    )
    if bool(state.get("event_ready")):
        return None
    pending = int(state.get("event_pending_count") or 0)
    earliest = state.get("event_pending_earliest")
    days = 30
    if isinstance(earliest, date):
        days = max(30, (target - earliest).days + 15)
    days = min(max(days, 1), 3000)
    return _action(
        sequence=sequence,
        action_id="event_validation_catchup",
        title="补齐事件验证与统计快照链",
        task_type="event.postmarket_pipeline",
        payload={
            "event_validation": {
                "days": days,
                "limit": min(max(pending, 1), _PENDING_EVENT_LIMIT),
                "max_symbols": 500,
                "sync_quotes": False,
                "force": False,
            },
            "event_study_snapshot": {
                "window_days": _EVENT_STUDY_WINDOW_DAYS,
                "force_refresh": True,
            },
        },
        idempotency_key=f"data-catchup:event-postmarket-pipeline:{target.isoformat()}:{pending}:{days}",
        reason=(
            f"发现 {pending} 条待验证事件，或 event-study snapshot 落后于已验证收益。"
        ),
        dependencies=("daily_quotes",),
        estimated_units=pending,
        notes=("Compatibility action ID now executes the canonical two-step event pipeline.",),
    )


def build_canonical_followup_actions(
    *,
    max_symbols: int,
    sequence: int = 1000,
    latest: dict[str, date | None] | None = None,
) -> list[dict[str, Any]]:
    """Build compatibility actions from one final-boundary/readiness snapshot."""
    boundaries = latest if latest is not None else latest_dataset_dates(ALL_MARKET_DATASETS)
    research_target = _common_date(boundaries, ("daily", "daily_basic", "adj_factors"))
    event_target = _common_date(boundaries, ("daily", "adj_factors"))
    if research_target is None and event_target is None:
        return []
    readiness = _canonical_pipeline_readiness(
        research_target=research_target,
        event_target=event_target,
    )
    actions: list[dict[str, Any]] = []
    factor_action = _factor_snapshot_catchup_action(
        sequence=sequence,
        target=research_target,
        max_symbols=max_symbols,
        readiness=readiness,
    )
    if factor_action is not None:
        actions.append(factor_action)
        sequence += 10
    event_action = _event_validation_catchup_action(
        sequence=sequence,
        target=event_target,
        readiness=readiness,
    )
    if event_action is not None:
        actions.append(event_action)
    return actions


def _common_date(latest: dict[str, date | None], datasets: tuple[str, ...]) -> date | None:
    values = [latest.get(dataset) for dataset in datasets]
    if not all(isinstance(value, date) for value in values):
        return None
    return min(value for value in values if isinstance(value, date))


def _canonical_pipeline_readiness(
    *,
    research_target: date | None,
    event_target: date | None,
) -> dict[str, Any]:
    target = event_target or research_target
    if target is None:
        return {"research_ready": False, "event_ready": False}
    event_window_start = target - timedelta(days=_EVENT_STUDY_WINDOW_DAYS - 1)
    row = _one(
        """
        WITH pending_candidates AS MATERIALIZED (
            SELECT i.id, i.event_id, i.created_at
            FROM event_stock_impacts i
            WHERE i.market_validation IS NULL
               OR i.market_validation = '{}'::jsonb
               OR COALESCE(i.market_validation->>'status', '')
                    IN ('pending', 'partial', 'insufficient_data')
            ORDER BY i.id ASC
            LIMIT :pending_limit
        ),
        pending_impacts AS MATERIALIZED (
            SELECT p.id, COALESCE(e.event_time, p.created_at)::date AS event_date
            FROM pending_candidates p
            JOIN event_records e ON e.event_id = p.event_id
        ),
        event_source AS MATERIALIZED (
            SELECT event_time::date AS source_latest_date
            FROM ts_event_returns
            WHERE event_time >= :event_window_start
              AND event_time < :event_window_end
            ORDER BY event_time DESC
            LIMIT 1
        )
        SELECT
            EXISTS (
                SELECT 1 FROM ts_factor_snapshots
                WHERE source = 'factor_service' AND factor_date = :research_target
                LIMIT 1
            ) AS factor_snapshot_ready,
            EXISTS (
                SELECT 1 FROM market_regime_snapshots
                WHERE data_latest_date = :research_target
                  AND scope = 'all_market' AND query_version = 'v1'
            ) AS regime_ready,
            EXISTS (
                SELECT 1 FROM data_coverage_snapshots
                WHERE snapshot_scope = 'global' AND query_version = 'v1'
                  AND source_latest_date >= :research_target
            ) AS coverage_snapshot_ready,
            ((SELECT COUNT(*) FROM data_coverage_summary_state
              WHERE table_name = ANY(CAST(:coverage_tables AS text[]))
                AND status = 'READY') = :coverage_table_count) AS coverage_summary_ready,
            EXISTS (SELECT 1 FROM daily_returns WHERE trade_date = :research_target LIMIT 1)
                AS daily_returns_ready,
            EXISTS (SELECT 1 FROM market_returns WHERE trade_date = :research_target)
                AS market_returns_ready,
            ((SELECT COUNT(DISTINCT factor) FROM factor_validation_daily_stats
              WHERE factor = ANY(CAST(:validation_factors AS text[]))
                AND horizon_days = :validation_horizon_days
                AND window_days = :validation_window_days
                AND quantiles = :validation_quantiles
                AND min_samples_per_date = :validation_min_samples
                AND data_latest_date = :research_target) = :validation_factor_count)
                AS factor_validation_ready,
            (SELECT COUNT(*) FROM pending_impacts) AS event_pending_count,
            (SELECT MIN(event_date) FROM pending_impacts) AS event_pending_earliest,
            (SELECT source_latest_date FROM event_source) AS event_source_latest,
            (SELECT source_latest_date FROM event_study_stat_snapshots
             WHERE snapshot_scope = 'global' AND query_version = 'v1'
               AND window_days = :event_window_days) AS event_snapshot_latest
        """,
        {
            "research_target": research_target or target,
            "pending_limit": _PENDING_EVENT_LIMIT,
            "coverage_tables": list(_COVERAGE_SUMMARY_TABLES),
            "coverage_table_count": len(_COVERAGE_SUMMARY_TABLES),
            "validation_factors": list(DEFAULT_FACTORS),
            "validation_factor_count": len(DEFAULT_FACTORS),
            "validation_horizon_days": _REFRESH_HORIZON_DAYS,
            "validation_window_days": _REFRESH_WINDOW_DAYS,
            "validation_quantiles": _CACHE_QUANTILES,
            "validation_min_samples": _CACHE_MIN_SAMPLES,
            "event_window_days": _EVENT_STUDY_WINDOW_DAYS,
            "event_window_start": event_window_start,
            "event_window_end": target + timedelta(days=1),
        },
    )
    if row is None:
        return {
            "research_ready": False,
            "research_missing": ["readiness_unknown"],
            "event_ready": False,
            "event_pending_count": 0,
            "event_pending_earliest": None,
        }
    research_fields = {
        "factor_snapshot": "factor_snapshot_ready",
        "market_regime": "regime_ready",
        "coverage_snapshot": "coverage_snapshot_ready",
        "coverage_summary": "coverage_summary_ready",
        "daily_returns": "daily_returns_ready",
        "market_returns": "market_returns_ready",
        "factor_validation": "factor_validation_ready",
    }
    research_missing = [name for name, field in research_fields.items() if not bool(row.get(field))]
    pending = int(row.get("event_pending_count") or 0)
    source_latest = _as_date(row.get("event_source_latest"))
    snapshot_latest = _as_date(row.get("event_snapshot_latest"))
    event_ready = pending == 0 and (source_latest is None or (snapshot_latest is not None and snapshot_latest >= source_latest))
    return {
        "research_ready": not research_missing,
        "research_missing": research_missing,
        "event_ready": event_ready,
        "event_pending_count": pending,
        "event_pending_earliest": _as_date(row.get("event_pending_earliest")),
        "event_source_latest": source_latest,
        "event_snapshot_latest": snapshot_latest,
    }


def _as_date(value: Any) -> date | None:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    try:
        return date.fromisoformat(str(value)) if value else None
    except ValueError:
        return None


def _fundamental_catchup_action(*, sequence: int, max_symbols: int) -> dict[str, Any] | None:
    targets = list_fundamental_incremental_targets(max_symbols=min(int(max_symbols), 300), stale_days=220, force=False)
    target_count = int(targets.get("target_count") or 0)
    if target_count <= 0:
        return None
    today = date.today()
    return _action(
        sequence=sequence,
        action_id="fundamental_incremental_catchup",
        title="补齐低频基本面增量",
        task_type="fundamental.incremental_sync",
        payload={
            "ts_codes": None,
            "max_symbols": min(int(max_symbols), 300),
            "stale_days": 220,
            "lookback_days": 460,
            "force": False,
            "workers": None,
        },
        idempotency_key=f"data-catchup:fundamental:{today.isoformat()}:{target_count}",
        reason=f"发现 {target_count} 个持仓/自选/近期事件/缺口股票的财务指标或三大报表过期。",
        dependencies=("stock_metadata",),
        estimated_units=target_count,
        notes=("Fundamental catch-up uses stale table detection, not a fixed daily window.",),
    )


def _action(
    *,
    sequence: int,
    action_id: str,
    title: str,
    task_type: str,
    payload: dict[str, Any],
    idempotency_key: str,
    reason: str,
    dependencies: tuple[str, ...],
    estimated_units: int | None,
    notes: tuple[str, ...] = (),
) -> dict[str, Any]:
    return {
        "sequence": int(sequence),
        "action_id": action_id,
        "title": title,
        "readiness": "ready_to_queue",
        "task_type": task_type,
        "payload": payload,
        "idempotency_key": idempotency_key,
        "reason": reason,
        "dependencies": list(dependencies),
        "estimated_units": estimated_units,
        "notes": list(notes),
    }


def _latest_open_trade_date(today: date, *, exchange: str) -> date | None:
    row = _one(
        """
        SELECT MAX(cal_date) AS cal_date
        FROM trade_calendar
        WHERE exchange = :exchange
          AND is_open = 1
          AND cal_date <= :today
        """,
        {"exchange": exchange, "today": today},
    )
    value = (row or {}).get("cal_date")
    if isinstance(value, date):
        return value
    return today if today.weekday() < 5 else None


def _plan_signature(actions: list[dict[str, Any]]) -> str:
    if not actions:
        return "none"
    text_value = "|".join(str(action.get("idempotency_key") or action.get("action_id")) for action in actions)
    return hashlib.sha1(text_value.encode("utf-8")).hexdigest()[:16]


def _scalar_date(sql: str, params: dict[str, Any] | None = None) -> date | None:
    try:
        value = fetch_val(sql, params or {})
        if isinstance(value, datetime):
            return value.date()
        return value if isinstance(value, date) else None
    except Exception:  # noqa: BLE001
        return None


def _scalar_int(sql: str, params: dict[str, Any] | None = None) -> int:
    try:
        value = fetch_val(sql, params or {})
        return int(value or 0)
    except Exception:  # noqa: BLE001
        return 0


def _one(sql: str, params: dict[str, Any] | None = None) -> dict[str, Any] | None:
    try:
        return fetch_one(sql, params or {})
    except Exception:  # noqa: BLE001
        return None


def _date_str(value: date | None) -> str | None:
    return value.isoformat() if isinstance(value, date) else None
