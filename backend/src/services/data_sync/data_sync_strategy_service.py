from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import date, datetime, timezone
from typing import Any

from src.infrastructure.postgres import fetch_one, fetch_val
from src.services.data_sync.coverage_read_service import read_materialized_coverage_facts


@dataclass(frozen=True)
class DatasetPolicy:
    key: str
    label: str
    table: str
    storage: str
    category: str
    date_expr: str | None
    entity_column: str | None
    history_backfill: bool
    default_start_policy: str
    incremental_policy: str
    realtime_policy: str
    can_reconstruct_history: bool
    scheduler_group: str
    freshness_sla: str
    dependencies: tuple[str, ...] = ()
    notes: str = ""


DATASET_POLICIES: tuple[DatasetPolicy, ...] = (
    DatasetPolicy(
        key="trade_calendar",
        label="交易日历",
        table="trade_calendar",
        storage="postgresql",
        category="market_base",
        date_expr="cal_date",
        entity_column=None,
        history_backfill=True,
        default_start_policy="baseline_to_next_year",
        incremental_policy="weekly_or_monthly_extend",
        realtime_policy="none",
        can_reconstruct_history=True,
        scheduler_group="low_frequency_maintenance",
        freshness_sla="must_cover_history_baseline_to_future_year",
        notes="所有交易日增量、缺口判断和 T+收益验证的时间轴。",
    ),
    DatasetPolicy(
        key="stock_metadata",
        label="股票基础信息",
        table="stock_metadata",
        storage="postgresql",
        category="market_base",
        date_expr="updated_at::date",
        entity_column="ts_code",
        history_backfill=True,
        default_start_policy="current_universe",
        incremental_policy="weekly_refresh",
        realtime_policy="none",
        can_reconstruct_history=True,
        scheduler_group="low_frequency_maintenance",
        freshness_sla="weekly",
        notes="名称、行业、上市状态、概念归属和股票池基础。",
    ),
    DatasetPolicy(
        key="daily_quotes",
        label="A股日线行情",
        table="ts_daily_quotes",
        storage="timescale",
        category="market_daily",
        date_expr="trade_date",
        entity_column="ts_code",
        history_backfill=True,
        default_start_policy="history_baseline_to_today",
        incremental_policy="every_trading_day_after_close",
        realtime_policy="request_time_quote_cache",
        can_reconstruct_history=True,
        scheduler_group="postmarket_incremental",
        freshness_sla="latest_open_trade_day",
        notes="技术指标、动量、回测、事件验证和组合收益的核心底座。",
    ),
    DatasetPolicy(
        key="daily_basic",
        label="每日指标",
        table="ts_daily_basic",
        storage="timescale",
        category="market_daily",
        date_expr="trade_date",
        entity_column="ts_code",
        history_backfill=True,
        default_start_policy="history_baseline_to_today",
        incremental_policy="every_trading_day_after_close",
        realtime_policy="none",
        can_reconstruct_history=True,
        scheduler_group="postmarket_incremental",
        freshness_sla="latest_open_trade_day",
        dependencies=("daily_quotes",),
        notes="PE/PB/PS、市值、换手率、估值分位和流动性因子。",
    ),
    DatasetPolicy(
        key="adj_factors",
        label="复权因子",
        table="ts_adj_factors",
        storage="timescale",
        category="market_daily",
        date_expr="trade_date",
        entity_column="ts_code",
        history_backfill=True,
        default_start_policy="history_baseline_to_today",
        incremental_policy="every_trading_day_after_close",
        realtime_policy="none",
        can_reconstruct_history=True,
        scheduler_group="postmarket_incremental",
        freshness_sla="latest_open_trade_day",
        dependencies=("daily_quotes",),
        notes="前复权价格、分红除权和送转后的连续价格序列。",
    ),
    DatasetPolicy(
        key="financial_indicators",
        label="财务指标",
        table="financial_indicators",
        storage="postgresql",
        category="fundamental",
        date_expr="end_date",
        entity_column="ts_code",
        history_backfill=True,
        default_start_policy="history_baseline_to_today",
        incremental_policy="nightly_recent_reports_weekly_gap_fill",
        realtime_policy="none",
        can_reconstruct_history=True,
        scheduler_group="low_frequency_maintenance",
        freshness_sla="quarterly_220_days",
        dependencies=("stock_metadata",),
        notes="ROE、利润率、资产负债率、流动比率等质量和杠杆因子。",
    ),
    DatasetPolicy(
        key="income_statements",
        label="利润表",
        table="income_statements",
        storage="postgresql",
        category="fundamental",
        date_expr="end_date",
        entity_column="ts_code",
        history_backfill=True,
        default_start_policy="history_baseline_to_today",
        incremental_policy="nightly_recent_reports_weekly_gap_fill",
        realtime_policy="none",
        can_reconstruct_history=True,
        scheduler_group="low_frequency_maintenance",
        freshness_sla="quarterly_220_days",
        dependencies=("stock_metadata",),
        notes="收入、利润和成长因子的源数据。",
    ),
    DatasetPolicy(
        key="balance_sheets",
        label="资产负债表",
        table="balance_sheets",
        storage="postgresql",
        category="fundamental",
        date_expr="end_date",
        entity_column="ts_code",
        history_backfill=True,
        default_start_policy="history_baseline_to_today",
        incremental_policy="nightly_recent_reports_weekly_gap_fill",
        realtime_policy="none",
        can_reconstruct_history=True,
        scheduler_group="low_frequency_maintenance",
        freshness_sla="quarterly_220_days",
        dependencies=("stock_metadata",),
        notes="资产、负债、权益和杠杆风险因子的源数据。",
    ),
    DatasetPolicy(
        key="cashflow_statements",
        label="现金流量表",
        table="cashflow_statements",
        storage="postgresql",
        category="fundamental",
        date_expr="end_date",
        entity_column="ts_code",
        history_backfill=True,
        default_start_policy="history_baseline_to_today",
        incremental_policy="nightly_recent_reports_weekly_gap_fill",
        realtime_policy="none",
        can_reconstruct_history=True,
        scheduler_group="low_frequency_maintenance",
        freshness_sla="quarterly_220_days",
        dependencies=("stock_metadata",),
        notes="经营现金流、自由现金流和盈利质量因子的源数据。",
    ),
    DatasetPolicy(
        key="stock_fund_flow_daily",
        label="日级个股资金流",
        table="ts_stock_fund_flows",
        storage="timescale",
        category="market_signal",
        date_expr="trade_date",
        entity_column="ts_code",
        history_backfill=True,
        default_start_policy="history_baseline_to_today",
        incremental_policy="every_trading_day_after_close",
        realtime_policy="focused_universe_intraday_fund_flow",
        can_reconstruct_history=True,
        scheduler_group="postmarket_incremental",
        freshness_sla="latest_open_trade_day",
        dependencies=("daily_quotes",),
        notes="事件确认、资金因子和短线情绪输入。",
    ),
    DatasetPolicy(
        key="stock_fund_flow_minutes",
        label="分钟个股资金流",
        table="ts_stock_fund_flow_minutes",
        storage="timescale",
        category="intraday_cache",
        date_expr="trade_time::date",
        entity_column="ts_code",
        history_backfill=False,
        default_start_policy="forward_only",
        incremental_policy="intraday_focused_universe",
        realtime_policy="holdings_watchlist_active_stock_page",
        can_reconstruct_history=False,
        scheduler_group="intraday_realtime_cache",
        freshness_sla="30_to_300_seconds_during_session",
        notes="盘中缓存，不按日线历史完整性验收。",
    ),
    DatasetPolicy(
        key="ths_hot_stocks",
        label="同花顺热榜快照",
        table="ts_ths_hot_stocks",
        storage="timescale",
        category="snapshot_signal",
        date_expr="snapshot_time::date",
        entity_column="ts_code",
        history_backfill=False,
        default_start_policy="forward_only",
        incremental_policy="intraday_3_to_5_minutes",
        realtime_policy="scheduled_snapshot_capture",
        can_reconstruct_history=False,
        scheduler_group="intraday_snapshot",
        freshness_sla="3_to_5_minutes_during_session",
        notes="旧快照不可重建，后续只能提高采样密度。",
    ),
    DatasetPolicy(
        key="dragon_tiger_details",
        label="龙虎榜明细",
        table="ts_dragon_tiger_details",
        storage="timescale",
        category="market_signal",
        date_expr="trade_date",
        entity_column="ts_code",
        history_backfill=True,
        default_start_policy="history_baseline_to_today",
        incremental_policy="every_trading_day_evening",
        realtime_policy="none",
        can_reconstruct_history=True,
        scheduler_group="postmarket_incremental",
        freshness_sla="latest_open_trade_day_or_empty_event_day",
        notes="事件型数据，不能按日线全历史覆盖率要求每天都有记录。",
    ),
    DatasetPolicy(
        key="news_articles",
        label="标准新闻",
        table="news_articles",
        storage="postgresql",
        category="news_event",
        date_expr="published_at::date",
        entity_column=None,
        history_backfill=True,
        default_start_policy="history_baseline_to_today_for_supported_sources",
        incremental_policy="intraday_and_global_polling",
        realtime_policy="source_specific_polling",
        can_reconstruct_history=True,
        scheduler_group="news_event_ingest",
        freshness_sla="minutes_to_hours_by_source",
        notes="新闻、公告、热榜、资金流和龙虎榜事件统一入口。",
    ),
    DatasetPolicy(
        key="announcement_insights",
        label="公告解析洞察",
        table="announcement_insights",
        storage="postgresql",
        category="news_event",
        date_expr="parsed_at::date",
        entity_column="ts_code",
        history_backfill=True,
        default_start_policy="history_baseline_to_today_for_cninfo",
        incremental_policy="after_announcement_ingest",
        realtime_policy="none",
        can_reconstruct_history=True,
        scheduler_group="news_event_ingest",
        freshness_sla="after_cninfo_sync",
        dependencies=("news_articles",),
        notes="公告质量最高，影响基本面事件和个股报告。",
    ),
    DatasetPolicy(
        key="factor_snapshots",
        label="因子快照",
        table="ts_factor_snapshots",
        storage="timescale",
        category="derived_factor",
        date_expr="factor_date",
        entity_column="ts_code",
        history_backfill=True,
        default_start_policy="history_baseline_to_today",
        incremental_policy="after_daily_and_fundamental_inputs",
        realtime_policy="none",
        can_reconstruct_history=True,
        scheduler_group="derived_after_market_data",
        freshness_sla="after_daily_inputs",
        dependencies=("daily_quotes", "daily_basic", "adj_factors"),
        notes="逐日历史 as-of 面板只使用可严格回放的日线、daily_basic 和复权因子；LLM 当前报告快照仍可叠加财报、事件和市场 regime。",
    ),
    DatasetPolicy(
        key="event_returns",
        label="事件验证收益",
        table="ts_event_returns",
        storage="timescale",
        category="derived_event",
        date_expr="event_time::date",
        entity_column="ts_code",
        history_backfill=True,
        default_start_policy="history_baseline_to_today",
        incremental_policy="after_daily_quotes_available",
        realtime_policy="none",
        can_reconstruct_history=True,
        scheduler_group="derived_after_market_data",
        freshness_sla="after_t_plus_horizon_quotes",
        dependencies=("news_articles", "daily_quotes"),
        notes="事件 T+1/T+3/T+5 市场验证闭环。",
    ),
)


def list_dataset_policies() -> list[dict[str, Any]]:
    return [asdict(policy) for policy in DATASET_POLICIES]


def build_data_sync_strategy_audit() -> dict[str, Any]:
    baseline = _history_baseline()
    datasets = [_audit_dataset(policy, baseline=baseline) for policy in DATASET_POLICIES]
    status_counts: dict[str, int] = {}
    action_counts: dict[str, int] = {}
    for item in datasets:
        status_counts[str(item["status"])] = status_counts.get(str(item["status"]), 0) + 1
        action_counts[str(item["recommended_action"])] = action_counts.get(str(item["recommended_action"]), 0) + 1
    return {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "history_baseline": baseline,
        "policy_count": len(DATASET_POLICIES),
        "status_counts": status_counts,
        "action_counts": action_counts,
        "datasets": datasets,
    }


BACKFILL_PLAN_SNAPSHOT = "snapshot"
BACKFILL_PLAN_EXECUTION_LIVE = "execution_live"


def build_data_backfill_plan(
    *,
    include_monitor: bool = False,
    max_symbols: int = 10000,
    evidence_mode: str = BACKFILL_PLAN_SNAPSHOT,
) -> dict[str, Any]:
    """Build a plan from either bounded GET evidence or execution-time live facts.

    The public GET intentionally keeps the default snapshot mode.  Workers must opt in
    to ``execution_live`` explicitly so a stale or missing snapshot can never authorize
    an empty run or an obsolete action set.
    """

    if evidence_mode == BACKFILL_PLAN_SNAPSHOT:
        facts = read_materialized_coverage_facts()
        snapshot = facts.get("snapshot") if facts.get("available") else None
        if not isinstance(snapshot, dict):
            return {
                "generated_at": datetime.now(timezone.utc).isoformat(),
                "status": "blocked",
                "reason": facts.get("reason") or "data coverage snapshot unavailable",
                "history_baseline": {},
                "actions": [],
                "action_counts": {},
                "notes": ["refresh data.coverage_snapshot asynchronously before generating a backfill plan"],
            }
        audit = snapshot
    elif evidence_mode == BACKFILL_PLAN_EXECUTION_LIVE:
        audit = build_data_sync_strategy_audit()
    else:
        raise ValueError(f"unsupported backfill plan evidence mode: {evidence_mode}")
    baseline = audit["history_baseline"]
    start = _date_value(baseline.get("start_date"))
    latest = _date_value(baseline.get("latest_date"))
    end = latest or date.today()
    if start is None:
        return {
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "status": "blocked",
            "reason": "daily quote history baseline is unavailable",
            "history_baseline": baseline,
            "actions": [],
            "action_counts": {},
            "notes": ["sync ts_daily_quotes before generating historical backfill plan"],
        }

    by_key = {item["policy"]["key"]: item for item in audit["datasets"]}
    actions: list[dict[str, Any]] = []
    sequence = 10

    market_repair_datasets = _market_repair_datasets(by_key, include_monitor=include_monitor)
    if market_repair_datasets["payload_datasets"]:
        actions.append(
            _plan_action(
                sequence=sequence,
                action_id="market_daily_repair_from_baseline",
                title="补齐日线 / 每日指标 / ETF 日线缺口",
                dataset_keys=market_repair_datasets["dataset_keys"],
                readiness="ready_to_queue",
                task_type="market.repair",
                payload={
                    "start_date": start.isoformat(),
                    "end_date": end.isoformat(),
                    "datasets": market_repair_datasets["payload_datasets"],
                },
                idempotency_key=f"data-sched:market-repair:{start.isoformat()}:{end.isoformat()}:{'-'.join(market_repair_datasets['payload_datasets'])}",
                reason="基础日线事实缺口会影响后续复权、因子、事件验证和回测。",
                dependencies=("trade_calendar",),
                estimated_units=_calendar_days(start, end) * len(market_repair_datasets["payload_datasets"]),
            )
        )
        sequence += 10

    if _needs_action(by_key, "adj_factors", include_monitor=include_monitor):
        actions.append(
            _plan_action(
                sequence=sequence,
                action_id="adj_factor_full_universe_backfill",
                title="补齐全市场复权因子",
                dataset_keys=("adj_factors",),
                readiness="ready_to_queue",
                task_type="market.adj_factor_backfill",
                payload={
                    "start_date": start.isoformat(),
                    "end_date": end.isoformat(),
                    "max_symbols": int(max_symbols),
                    "ts_codes": None,
                    "workers": None,
                },
                idempotency_key=f"data-sched:adj-factor:{start.isoformat()}:{end.isoformat()}",
                reason="复权因子缺口会导致前复权价格、动量、技术指标和分红除权校正不可靠。",
                dependencies=("daily_quotes", "stock_metadata"),
                estimated_units=baseline.get("quote_entities"),
                notes=("按日线股票池逐只同步 Tushare adj_factor，使用系统 Tushare 并发/限速配置。",),
            )
        )
        sequence += 10

    fundamental_keys = [
        key
        for key in ("financial_indicators", "income_statements", "balance_sheets", "cashflow_statements")
        if _needs_action(by_key, key, include_monitor=include_monitor)
    ]
    if fundamental_keys:
        actions.append(
            _plan_action(
                sequence=sequence,
                action_id="fundamental_full_universe_backfill",
                title="补齐财务指标与三大报表",
                dataset_keys=tuple(fundamental_keys),
                readiness="requires_task_handler",
                task_type="fundamental.backfill",
                payload={
                    "start_date": start.isoformat(),
                    "end_date": end.isoformat(),
                    "datasets": fundamental_keys,
                    "universe": "stock_metadata_active_and_recently_quoted",
                    "workers": "system_tushare_parallel_workers",
                },
                idempotency_key=f"data-sched:fundamental:{start.isoformat()}:{end.isoformat()}:{'-'.join(fundamental_keys)}",
                reason="财报和财务指标是质量、成长、杠杆、现金流和估值增长因子的源数据。",
                dependencies=("stock_metadata",),
                estimated_units=baseline.get("quote_entities"),
                notes=("已有 bulk service `sync_fundamentals_for_codes()`，但还需要接入 task_runs handler、进度、取消和幂等键。",),
            )
        )
        sequence += 10

    signal_keys = [
        key
        for key in ("stock_fund_flow_daily", "dragon_tiger_details")
        if _needs_action(by_key, key, include_monitor=include_monitor)
    ]
    if signal_keys:
        actions.append(
            _plan_action(
                sequence=sequence,
                action_id="market_signal_backfill_from_baseline",
                title="补齐日级资金流与龙虎榜市场信号",
                dataset_keys=tuple(signal_keys),
                readiness="ready_to_queue",
                task_type="market.signal_backfill",
                payload={
                    "days": _calendar_days(start, end),
                    "max_symbols": int(max_symbols),
                    "include_fund_flow": "stock_fund_flow_daily" in signal_keys,
                    "include_dragon_tiger": "dragon_tiger_details" in signal_keys,
                    "include_hot_snapshot": False,
                    "align_to_quote_history_start": True,
                    "fund_flow_workers": None,
                    "dry_run": False,
                },
                idempotency_key=f"data-sched:market-signal:{start.isoformat()}:{end.isoformat()}:{'-'.join(signal_keys)}",
                reason="资金流和龙虎榜用于事件确认、资金因子和市场信号事件闭环。",
                dependencies=("daily_quotes",),
                estimated_units=baseline.get("quote_entities"),
                notes=("热榜是 forward-only 快照，不放入历史回补动作；只在盘中调度采样。",),
            )
        )
        sequence += 10

    if _needs_action(by_key, "news_articles", include_monitor=include_monitor):
        actions.append(
            _plan_action(
                sequence=sequence,
                action_id="news_provider_history_backfill",
                title="补齐可回放新闻源历史",
                dataset_keys=("news_articles",),
                readiness="ready_to_queue",
                task_type="news.provider_backfill",
                payload={
                    "start_date": start.isoformat(),
                    "end_date": end.isoformat(),
                    "sources": ["cninfo", "gdelt"],
                    "max_symbols": min(int(max_symbols), 300),
                    "limit_per_source": 50,
                    "window_days": 90,
                    "ts_codes": None,
                    "workers": None,
                },
                idempotency_key=f"data-sched:news-provider:{start.isoformat()}:{end.isoformat()}",
                reason="新闻和公告是事件抽取、公告洞察和个股报告近期/历史事件输入。",
                dependencies=("stock_metadata",),
                estimated_units=None,
                notes=("仅 CNINFO 和 GDELT 纳入历史窗口回放；东财个股/全球和新浪滚动仍作为近期/forward-only 调度来源。CNINFO/GDELT 回放使用有限并发；CNINFO 默认较大窗口，命中 pageSize 上限时自动拆分，避免串行窗口扫描过慢且不降低完整性。",),
            )
        )
        sequence += 10

    if _needs_action(by_key, "announcement_insights", include_monitor=include_monitor):
        actions.append(
            _plan_action(
                sequence=sequence,
                action_id="announcement_insights_backfill",
                title="补齐公告解析洞察",
                dataset_keys=("announcement_insights",),
                readiness="ready_to_queue",
                task_type="announcement.insights_backfill",
                payload={"ts_code": None, "limit": 5000},
                idempotency_key=f"data-sched:announcement-insights:{start.isoformat()}:{end.isoformat()}",
                reason="公告解析用于基本面事件、风险提示、分红除权和个股报告关键驱动。",
                dependencies=("news_articles",),
                estimated_units=None,
            )
        )
        sequence += 10

    if _needs_action(by_key, "factor_snapshots", include_monitor=include_monitor):
        actions.append(
            _plan_action(
                sequence=sequence,
                action_id="factor_history_backfill",
                title="补齐逐日历史 as-of 因子面板",
                dataset_keys=("factor_snapshots",),
                readiness="ready_to_queue",
                task_type="factor.history_backfill",
                payload={
                    "start_date": start.isoformat(),
                    "end_date": end.isoformat(),
                    "max_symbols": int(max_symbols),
                    "ts_codes": None,
                    "chunk_days": 120,
                },
                idempotency_key=f"data-sched:factor-history:{start.isoformat()}:{end.isoformat()}",
                reason="历史因子研究需要逐日 as-of 面板，不能用最新快照替代。",
                dependencies=("daily_quotes", "daily_basic", "adj_factors"),
                estimated_units=baseline.get("quote_entities"),
                notes=("该动作只回放可由历史日线/daily_basic/复权因子严格重建的估值、流动性、动量和 composite；财报/事件当前快照仍由 factor.snapshot_backfill 服务报告输入。",),
            )
        )
        sequence += 10

    if _needs_action(by_key, "event_returns", include_monitor=include_monitor):
        actions.append(
            _plan_action(
                sequence=sequence,
                action_id="event_validation_backfill",
                title="补齐事件 T+收益验证",
                dataset_keys=("event_returns",),
                readiness="ready_to_queue",
                task_type="event.validation_backfill",
                payload={
                    "days": _calendar_days(start, end),
                    "limit": 5000,
                    "max_symbols": 500,
                    "sync_quotes": False,
                    "force": False,
                },
                idempotency_key=f"data-sched:event-validation:{start.isoformat()}:{end.isoformat()}",
                reason="事件验证依赖日线形成，补齐后事件研究和 LLM 报告才能引用历史有效性。",
                dependencies=("news_articles", "daily_quotes"),
                estimated_units=None,
                notes=("最新事件仍可能因未来 T+3/T+5 行情未形成而保持 pending，这属于正常状态。",),
            )
        )

    action_counts: dict[str, int] = {}
    for action in actions:
        key = str(action["readiness"])
        action_counts[key] = action_counts.get(key, 0) + 1

    return {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "status": "ready" if actions else "no_action_needed",
        "history_baseline": baseline,
        "start_date": start.isoformat(),
        "end_date": end.isoformat(),
        "include_monitor": bool(include_monitor),
        "max_symbols": int(max_symbols),
        "action_counts": action_counts,
        "actions": actions,
        "notes": [
            "This endpoint only generates an execution plan; it does not enqueue tasks.",
            "Automatic historical backfill is bounded by the dynamic daily quote baseline unless a user explicitly requests longer history.",
        ],
    }


def _history_baseline() -> dict[str, Any]:
    quote_bounds = _table_bounds("ts_daily_quotes", "trade_date", "ts_code")
    earliest = quote_bounds.get("earliest")
    latest = quote_bounds.get("latest")
    return {
        "source_table": "ts_daily_quotes",
        "start_date": earliest,
        "latest_date": latest,
        "dynamic": True,
        "rule": "automatic historical backfill starts at MIN(ts_daily_quotes.trade_date); longer history must be explicitly requested by user",
        "quote_rows": quote_bounds.get("rows"),
        "quote_entities": quote_bounds.get("entities"),
        "available": quote_bounds.get("table_exists") and earliest is not None,
    }


def _audit_dataset(policy: DatasetPolicy, *, baseline: dict[str, Any]) -> dict[str, Any]:
    bounds = _table_bounds(policy.table, policy.date_expr, policy.entity_column)
    status, recommended_action, warnings = _classify(policy, bounds, baseline)
    return {
        "policy": asdict(policy),
        "coverage": bounds,
        "status": status,
        "recommended_action": recommended_action,
        "warnings": warnings,
        "coverage_interpretation": _coverage_interpretation(
            policy,
            status=status,
            recommended_action=recommended_action,
            warnings=warnings,
        ),
    }


def _classify(policy: DatasetPolicy, bounds: dict[str, Any], baseline: dict[str, Any]) -> tuple[str, str, list[str]]:
    warnings: list[str] = []
    if not bounds.get("table_exists"):
        return "table_missing", "create_or_migrate_table", [f"{policy.table} does not exist"]
    rows = int(bounds.get("rows") or 0)
    if rows <= 0:
        if policy.history_backfill and policy.can_reconstruct_history:
            return "empty", "backfill_history_from_baseline", ["table has no rows"]
        return "empty_forward_only", "collect_forward", ["snapshot/cache dataset has no historical rows"]

    if policy.key == "dragon_tiger_details":
        return "event_sparse", "monitor_or_evening_incremental", ["event-type dataset may be empty on quiet trading days; do not compare earliest row to daily quote baseline"]

    if policy.key == "announcement_insights":
        return "ready", "monitor", ["parsed_at is processing time; historical completeness is governed by cninfo/news coverage, not by parsed_at baseline"]

    if policy.key in {"stock_metadata", "news_articles"}:
        return "ready", "monitor", warnings

    if not policy.history_backfill or not policy.can_reconstruct_history:
        if policy.default_start_policy == "forward_only":
            return "forward_only", "increase_future_sampling_if_needed", ["old history is not reliably reconstructable"]
        return "ready", "monitor", warnings

    base_start = _date_value(baseline.get("start_date"))
    quote_latest = _date_value(baseline.get("latest_date"))
    earliest = _date_value(bounds.get("earliest"))
    latest = _date_value(bounds.get("latest"))

    if policy.default_start_policy.startswith("history_baseline") and base_start and earliest and earliest > base_start:
        warnings.append(f"earliest {earliest.isoformat()} is after history baseline {base_start.isoformat()}")
        return "history_gap", "backfill_history_from_baseline", warnings

    if policy.freshness_sla == "quarterly_220_days":
        if quote_latest and latest and (quote_latest - latest).days > 220:
            warnings.append(f"latest {latest.isoformat()} is older than quote latest by more than 220 days")
            return "stale", "run_recent_fundamental_incremental", warnings
        return "ready", "monitor", warnings

    if policy.key == "trade_calendar":
        if base_start and earliest and earliest > base_start:
            warnings.append("trade calendar does not cover quote baseline")
            return "history_gap", "extend_trade_calendar", warnings
        if quote_latest and latest and latest < quote_latest:
            warnings.append("trade calendar does not cover latest quote date")
            return "stale", "extend_trade_calendar", warnings
        return "ready", "monitor", warnings

    if policy.key == "event_returns":
        if quote_latest and latest and latest < quote_latest:
            return "needs_validation", "run_event_validation_after_quotes", ["event returns lag latest quote date; this can be normal before T+horizon data exists"]
        return "ready", "monitor", warnings

    if policy.key == "factor_snapshots":
        if quote_latest and latest and latest < quote_latest:
            warnings.append("factor snapshots lag latest quote date")
            return "stale", "recompute_factor_snapshots", warnings
        return "ready", "monitor", warnings

    if policy.incremental_policy.startswith("every_trading_day") and quote_latest and latest and latest < quote_latest:
        warnings.append(f"latest {latest.isoformat()} is before quote latest {quote_latest.isoformat()}")
        return "stale", "run_incremental_sync", warnings

    return "ready", "monitor", warnings


def _coverage_interpretation(
    policy: DatasetPolicy,
    *,
    status: str,
    recommended_action: str,
    warnings: list[str],
) -> dict[str, Any]:
    if status in {"forward_only", "empty_forward_only"}:
        return {
            "category": "known_limit",
            "actionable_gap": False,
            "display_level": "info",
            "explanation": f"{policy.label} 是前向采集/盘中快照型数据，旧历史不可可靠重建；后续通过调度提高采样密度。",
            "recommended_action": recommended_action,
        }
    if status == "event_sparse":
        return {
            "category": "event_sparse",
            "actionable_gap": False,
            "display_level": "info",
            "explanation": f"{policy.label} 是事件型数据，安静交易日天然可能没有记录，不能按日线全历史连续覆盖率验收。",
            "recommended_action": recommended_action,
        }
    if policy.key == "announcement_insights" and status == "ready":
        return {
            "category": "processing_time_snapshot",
            "actionable_gap": False,
            "display_level": "info",
            "explanation": "公告洞察的 parsed_at 是解析处理时间，不代表公告披露历史起点；历史完整性应看 cninfo 新闻/公告来源覆盖和按需 full 解析策略。",
            "recommended_action": recommended_action,
        }
    if status in {"history_gap", "table_missing", "empty", "stale"}:
        return {
            "category": "actionable_gap",
            "actionable_gap": True,
            "display_level": "warning",
            "explanation": "该数据集相对日线历史基准或 freshness SLA 存在可处理缺口。",
            "recommended_action": recommended_action,
        }
    if status == "needs_validation":
        return {
            "category": "validation_lag",
            "actionable_gap": True,
            "display_level": "warning",
            "explanation": "事件收益验证滞后于最新日线，可能是 T+3/T+5 后续行情尚未形成，也可能需要补跑事件验证。",
            "recommended_action": recommended_action,
        }
    return {
        "category": "ready",
        "actionable_gap": False,
        "display_level": "ok",
        "explanation": "当前口径下覆盖正常。",
        "recommended_action": recommended_action,
        "warnings": warnings,
    }


def _table_bounds(table: str, date_expr: str | None, entity_column: str | None) -> dict[str, Any]:
    if not _table_exists(table):
        return {"table": table, "table_exists": False, "rows": 0, "entities": None, "earliest": None, "latest": None}
    select_parts = ["COUNT(*) AS rows"]
    if date_expr:
        select_parts.append(f"MIN(({date_expr})::date) AS earliest")
        select_parts.append(f"MAX(({date_expr})::date) AS latest")
    else:
        select_parts.append("NULL::date AS earliest")
        select_parts.append("NULL::date AS latest")
    if entity_column:
        select_parts.append(f"COUNT(DISTINCT {entity_column}) AS entities")
    else:
        select_parts.append("NULL::bigint AS entities")
    sql = f"SELECT {', '.join(select_parts)} FROM {table}"
    row = fetch_one(sql) or {}
    return {
        "table": table,
        "table_exists": True,
        "rows": int(row.get("rows") or 0),
        "entities": int(row["entities"]) if row.get("entities") is not None else None,
        "earliest": _iso_date(row.get("earliest")),
        "latest": _iso_date(row.get("latest")),
    }


def _table_exists(table: str) -> bool:
    return bool(fetch_val("SELECT to_regclass(:table_name) IS NOT NULL", {"table_name": table}))


def _date_value(value: Any) -> date | None:
    if value in (None, ""):
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    text_value = str(value)[:10]
    try:
        return date.fromisoformat(text_value)
    except ValueError:
        return None


def _iso_date(value: Any) -> str | None:
    parsed = _date_value(value)
    return parsed.isoformat() if parsed else None


def _needs_action(by_key: dict[str, dict[str, Any]], key: str, *, include_monitor: bool) -> bool:
    item = by_key.get(key)
    if not item:
        return False
    if include_monitor:
        return str(item.get("recommended_action")) != "increase_future_sampling_if_needed"
    return str(item.get("recommended_action")) not in {"monitor", "increase_future_sampling_if_needed"}


def _market_repair_datasets(by_key: dict[str, dict[str, Any]], *, include_monitor: bool) -> dict[str, list[str]]:
    mapping = {
        "daily_quotes": "daily",
        "daily_basic": "daily_basic",
    }
    dataset_keys: list[str] = []
    payload_datasets: list[str] = []
    for key, dataset in mapping.items():
        if _needs_action(by_key, key, include_monitor=include_monitor):
            dataset_keys.append(key)
            payload_datasets.append(dataset)
    return {"dataset_keys": dataset_keys, "payload_datasets": payload_datasets}


def _calendar_days(start: date, end: date) -> int:
    return max(1, (end - start).days + 1)


def _plan_action(
    *,
    sequence: int,
    action_id: str,
    title: str,
    dataset_keys: tuple[str, ...] | list[str],
    readiness: str,
    task_type: str,
    payload: dict[str, Any],
    idempotency_key: str,
    reason: str,
    dependencies: tuple[str, ...] | list[str] = (),
    estimated_units: Any = None,
    notes: tuple[str, ...] | list[str] = (),
) -> dict[str, Any]:
    return {
        "sequence": int(sequence),
        "action_id": action_id,
        "title": title,
        "dataset_keys": list(dataset_keys),
        "readiness": readiness,
        "task_type": task_type,
        "payload": payload,
        "idempotency_key": idempotency_key,
        "reason": reason,
        "dependencies": list(dependencies),
        "estimated_units": estimated_units,
        "notes": list(notes),
    }
