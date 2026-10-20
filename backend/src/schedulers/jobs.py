"""阶段9：预定义的 A 股投研任务，按盘前/盘中/盘后/周末分组。

新闻调度（V2，配合 news_service V2 重构）：
  - intraday_telegraph_sync     盘中每 5min 拉电报（sina_roll）
                                 通过 handler 内时间闸门限制 9:30-15:00 工作日。
  - news_global_sync            备用快讯入口（eastmoney_global），默认关闭；
                                 常规快讯已合并进 ingest_global_news。
  - cls_news_backup_sync        财联社独立备份源，每 30min 在盘中窗口拉取；
                                 不改变现有主源与默认源列表。
  - stock_news_premarket_sync   盘前 08:30 工作日各拉一次个股新闻
                                 （eastmoney_stock，股票池=持仓+自选+显式 ts_codes）。
  - stock_news_postmarket_sync  盘后 15:30 工作日各拉一次个股新闻。
"""
from __future__ import annotations

import logging
from datetime import date, datetime, time as dtime, timedelta, timezone
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import text

from src.config import system_health_config
from src.infrastructure.postgres import session_scope
from src.infrastructure.task_errors import TaskConcurrencyConflict
from src.infrastructure.task_queue import enqueue_task_run
from src.infrastructure.tenant_context import DB_ROLE_BYPASS, db_role_context
from src.services.ops import config_service
from src.services.account import account_workspace_service
from src.services.market.index_daily_service import refresh_index_daily_today
from src.services.market.dragon_tiger_seats_service import sync_latest_dragon_tiger_seats
from src.services.data_sync.data_catchup_plan_service import build_data_catchup_plan
from src.services.data_sync.data_incremental_schedule_service import (
    build_morning_adj_factor_decision,
    build_postmarket_enrichment_decision,
    build_postmarket_followup_decision,
    build_postmarket_incremental_decision,
)
from src.services.data_sync.data_source_health_service import run_health_check
from src.services.data_sync.scheduler_decision_service import record_postmarket_gate_decision
from src.services.data_sync.data_sync_unit_service import (
    cleanup_terminal_sync_units,
)
from src.services.market.market_data_service import sync_stock_basic
from src.services.report.report_service import save_report
from src.services.data_sync.scheduler_service import SCHEDULED_SLOT_ARG, JobDefinition, register_job
from src.services.ops.system_health_service import record_system_health_snapshot
from src.services.ops.ops_monitoring_service import timescale_policy_health
from src.services.data_sync.task_run_service import (
    create_task_run,
    mark_task_failed,
    reclaim_expired_task_runs,
    reclaim_stale_queued_task_runs,
    task_run_reuse_reason,
    task_run_should_dispatch,
)
from src.services.ops.watchlist_service import list_watchlist_ts_codes

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# 时间闸门工具
# ---------------------------------------------------------------------------

# A 股交易时段（含集合竞价 9:15）—— 这里取 9:30 开盘到 15:00 收盘
_INTRADAY_START = dtime(9, 30)
_INTRADAY_END = dtime(15, 0)
_SHANGHAI_TZ = ZoneInfo("Asia/Shanghai")


def _is_intraday_window(now: datetime | None = None) -> bool:
    """是否处于 A 股盘中时段（工作日 9:30-15:00）。"""
    now = now or datetime.now()
    if now.weekday() >= 5:  # 周六周日
        return False
    return _INTRADAY_START <= now.time() <= _INTRADAY_END


def _scheduler_slot(interval_minutes: int, now: datetime | None = None) -> str:
    current = now or datetime.now()
    interval = max(int(interval_minutes), 1)
    minute = (current.minute // interval) * interval
    slot = current.replace(minute=minute, second=0, microsecond=0)
    return slot.strftime("%Y%m%d_%H%M")


def _internal_scheduled_slot(args: dict[str, Any]) -> datetime | None:
    raw = args.get(SCHEDULED_SLOT_ARG)
    if isinstance(raw, datetime):
        return raw
    if raw in (None, ""):
        return None
    try:
        return datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
    except ValueError:
        logger.warning("scheduler internal slot is invalid: %r", raw)
        return None


def _fundamental_target_date(
    args: dict[str, Any],
    *,
    allow_explicit_ann_date: bool = True,
) -> str:
    scheduled_slot = _internal_scheduled_slot(args)
    if scheduled_slot is not None:
        if scheduled_slot.tzinfo is None:
            local_slot = scheduled_slot.replace(tzinfo=_SHANGHAI_TZ)
        else:
            local_slot = scheduled_slot.astimezone(_SHANGHAI_TZ)
        return local_slot.date().isoformat()
    explicit = args.get("ann_date") if allow_explicit_ann_date else None
    if isinstance(explicit, datetime):
        return explicit.date().isoformat()
    if isinstance(explicit, date):
        return explicit.isoformat()
    if explicit not in (None, ""):
        raw = str(explicit)
        for date_format in ("%Y-%m-%d", "%Y%m%d", "%Y/%m/%d"):
            try:
                return datetime.strptime(raw, date_format).date().isoformat()
            except ValueError:
                continue
        raise ValueError("ann_date must be a calendar date")
    return datetime.now(timezone.utc).astimezone(_SHANGHAI_TZ).date().isoformat()


# ---------------------------------------------------------------------------
# 报告 / 行情同步
# ---------------------------------------------------------------------------


def job_premarket_report(args: dict[str, Any]) -> dict[str, Any]:
    """盘前报告：07:30。"""
    return _enqueue_scheduler_task(
        task_type="report.premarket",
        payload={
            "portfolio_id": None,
            "family_id": None,
            "account_id": args.get("account_id"),
            "user_id": args.get("user_id"),
            "llm_profile_id": args.get("llm_profile_id"),
            "skip_llm": args.get("skip_llm", False),
            "skip_notify": args.get("skip_notify", False),
            "notify_channels": args.get("notify_channels"),
        },
        idempotency_key=f"scheduler:premarket_report:{date.today().isoformat()}",
        max_retries=1,
        timeout_seconds=1800,
    )


def job_postmarket_quote_sync(args: dict[str, Any]) -> dict[str, Any]:
    """盘后全市场行情增量同步：交易日晚 20:00 后尝试。"""
    if not config_service.is_system_tushare_configured():
        logger.info("postmarket job skip: Tushare 未配置")
        return {"skipped": True, "reason": "Tushare missing"}
    decision = build_postmarket_incremental_decision(
        min_sync_hour=int(args.get("min_sync_hour") or 20),
        days_back=int(args.get("days_back") or 10),
        datasets=args.get("datasets"),
    )
    if not decision.get("should_queue"):
        return {"skipped": True, **decision}
    payload = dict(decision.get("payload") or {})
    return _enqueue_scheduler_task(
        task_type="market.incremental_sync",
        payload=payload,
        idempotency_key=f"scheduler:postmarket_quote_sync:{decision.get('idempotency_suffix')}",
        max_retries=1,
        timeout_seconds=3600,
    )


def job_postmarket_index_daily_sync(args: dict[str, Any]) -> dict[str, Any]:
    """盘后指数日线保鲜:benchmark 8 指数取当日 bar upsert(腾讯 fqkline、不封;last-wins)。

    轻量(8 码、单请求各一)故 job 内联跑;源挂→degraded 诚实标(不造假、不激进轮询)。gate 走 JobDefinition
    (交易日 cron + skip_holidays);指数无需 Tushare 配置。
    """
    result = refresh_index_daily_today(days_back=int(args.get("days_back") or 5))
    logger.info("postmarket index daily sync: %s", result)
    return result


def job_zt_pool_archive(args: dict[str, Any]) -> dict[str, Any]:
    """盘后涨停池归档(裁定包 2026-07-09·迁移 092):三池(zt/zb/yesterday)当日快照落
    ts_zt_pool——on-demand Redis TTL 缓存不留历史·归档表晚一天=历史永久缺一天。

    轻量(3 请求·几百行 upsert)→ job 内联;degraded 池诚实跳过(不写假空日);
    幂等 (trade_date, tier, ts_code) 重跑覆盖。
    """
    from src.services.providers.eastmoney_zt_pool_service import archive_zt_pool

    result = archive_zt_pool(args.get("date"))
    logger.info("zt pool archive: %s", result)
    return result


def job_postmarket_dragon_tiger_seats(args: dict[str, Any]) -> dict[str, Any]:
    """盘后龙虎榜席位:对 summary 最近上榜日拉全席位落表(~100-200 节流调、going-forward)。

    走 Part B 东财节流入口(串行);源挂的股→degraded 诚实标(不造假、不激进轮询)。gate 走 JobDefinition(交易日 cron + skip_holidays)。
    """
    result = sync_latest_dragon_tiger_seats()
    logger.info("postmarket dragon-tiger seats sync: %s", result)
    return result


def job_morning_adj_factor_sync(args: dict[str, Any]) -> dict[str, Any]:
    """ADJ-T0 ①:交易日晨间复权因子 T0 同步(09:25·Tushare 盘前 09:15-09:20 即入库)——
    target=当日·不继承 daily 的 lag_days=1 gate;非交易日/已同步 skip(decision 幂等)。"""
    if not config_service.is_system_tushare_configured():
        logger.info("morning adj_factor sync skip: Tushare 未配置")
        return {"skipped": True, "reason": "Tushare missing"}
    decision = build_morning_adj_factor_decision()
    if not decision.get("should_queue"):
        return {"skipped": True, **decision}
    payload = dict(decision.get("payload") or {})
    return _enqueue_scheduler_task(
        task_type="market.incremental_sync",
        payload=payload,
        idempotency_key=f"scheduler:morning_adj_factor_sync:{decision.get('idempotency_suffix')}",
        max_retries=1,
        timeout_seconds=1800,
    )


def job_postmarket_enrichment_sync(args: dict[str, Any]) -> dict[str, Any]:
    """盘后复权因子和日级资金流增量(20:30 当日补偿轮·ADJ-T0 ② target=当前 open trade date)。"""
    if not config_service.is_system_tushare_configured():
        logger.info("postmarket enrichment skip: Tushare 未配置")
        return {"skipped": True, "reason": "Tushare missing"}
    decision = build_postmarket_enrichment_decision(
        min_ready_hour=int(args.get("min_ready_hour") or 20),
        days_back_limit=int(args.get("days_back_limit") or 10),
        datasets=args.get("datasets"),
    )
    if not decision.get("should_queue"):
        return {"skipped": True, **decision}
    payload = dict(decision.get("payload") or {})
    return _enqueue_scheduler_task(
        task_type="market.incremental_sync",
        payload=payload,
        idempotency_key=f"scheduler:postmarket_enrichment_sync:{decision.get('idempotency_suffix')}",
        max_retries=1,
        timeout_seconds=3600,
    )


def _postmarket_followup_gate(
    args: dict[str, Any],
    *,
    required_datasets: list[str] | None = None,
) -> dict[str, Any]:
    decision = build_postmarket_followup_decision(
        min_ready_hour=int(args.get("min_ready_hour") or 20),
        required_datasets=required_datasets or args.get("required_datasets") or ["daily"],
    )
    expected_task = args.get("__expected_task")
    if expected_task is not None and decision.get("kind") == "postmarket_followup_gate":
        decision = {
            **decision,
            "gate_audit": record_postmarket_gate_decision(expected_task=expected_task, gate=decision),
        }
    if not decision.get("should_queue"):
        return {"skipped": True, **decision}
    return decision


def job_postmarket_announcement_insights(args: dict[str, Any]) -> dict[str, Any]:
    gate = _postmarket_followup_gate(args, required_datasets=["daily"])
    if not gate.get("should_queue"):
        return gate
    return _enqueue_scheduler_task(
        task_type="announcement.insights_backfill",
        payload={"ts_code": args.get("ts_code"), "limit": int(args.get("limit") or 500)},
        idempotency_key=f"scheduler:postmarket_announcement_insights:{gate.get('idempotency_suffix')}",
        max_retries=1,
        timeout_seconds=1800,
    )


def _enqueue_research_snapshot_pipeline(target: str, args: dict[str, Any]) -> dict[str, Any]:
    """research pipeline 入队单点(ADJ-T0 ⑦:21:00 定时 job 与 watcher 共用——幂等键与
    payload 同源,谁先到谁建、后者被 create_task_run 幂等去重=恒不重跑)。"""
    payload = {
        "factor_snapshot": {
            "start_date": target,
            "end_date": target,
            "max_symbols": int(args.get("max_symbols") or 10000),
            "include_external": bool(args.get("include_external", False)),
            "workers": args.get("workers"),
        },
        "market_regime_snapshot": {"force_refresh": True},
        "data_coverage_snapshot": {"force_refresh": True},
        "data_coverage_summary": {"force_refresh": True},
        "daily_returns": {"force_refresh": True},
        "factor_validation": {"force_refresh": True},
    }
    return _enqueue_scheduler_task(
        task_type="market.research_snapshot_pipeline",
        payload=payload,
        idempotency_key=f"scheduler:postmarket_research_snapshot_pipeline:{target}",
        max_retries=1,
        timeout_seconds=9000,
    )


def job_postmarket_research_snapshot_pipeline(args: dict[str, Any]) -> dict[str, Any]:
    """盘后研究快照链路：因子快照 -> 市场状态/风格 -> 数据覆盖快照 -> 覆盖摘要刷新 -> 日收益物化刷新 -> 因子验证缓存刷新。"""
    gate = _postmarket_followup_gate(
        {**args, "__expected_task": "market.research_snapshot_pipeline"},
        required_datasets=["daily", "daily_basic", "adj_factors"],
    )
    if not gate.get("should_queue"):
        return gate
    return _enqueue_research_snapshot_pipeline(str(gate.get("target_trade_date")), args)


def job_data_ready_watcher(args: dict[str, Any]) -> dict[str, Any]:
    """ADJ-T0 ⑦:数据就绪 watcher(每 10min tick·handler 内窗口/交易日闸门·命中即停)。
    probe 命中→enqueue sync(幂等按日)→三集当日行数全过阈→enqueue research pipeline
    (与 21:00 定时 job 同幂等键=恒不重跑)。现有定时任务一律保留兜底。"""
    if not config_service.is_system_tushare_configured():
        return {"skipped": True, "reason": "Tushare missing"}
    from src.services.data_sync.data_incremental_schedule_service import _today_trade_date
    from src.services.data_sync.data_ready_watcher_service import run_data_ready_watcher_tick

    now = datetime.now()
    target = _today_trade_date(now.date(), exchange="SSE")
    if target is None:
        return {"skipped": True, "reason": "not_open_trade_day"}

    def _enqueue_sync(kind: str, datasets: list[str], day: date) -> dict[str, Any]:
        return _enqueue_scheduler_task(
            task_type="market.incremental_sync",
            payload={"days_back": 1, "datasets": datasets, "end_date": day.isoformat()},
            idempotency_key=f"watcher:data_ready_sync:{kind}:{day.isoformat()}",
            max_retries=1,
            timeout_seconds=3600,
        )

    return run_data_ready_watcher_tick(
        now=now,
        target=target,
        client_factory=config_service.make_system_tushare_client,
        enqueue_sync=_enqueue_sync,
        enqueue_research=lambda day: _enqueue_research_snapshot_pipeline(day.isoformat(), args),
    )


def job_watchlist_stage_sync(args: dict[str, Any]) -> dict[str, Any]:
    """B-4 补丁①(b):盘后兜底当前态检测(全用户)——建仓→HOLDING(池外建行+fill 锚)/清仓→ARCHIVED。

    sync 失败/手工补录场景靠这趟追平(自愈);当前态幂等、与导入 hook 重复无害;分类计数上报。
    """
    from src.services.watchlist_stage_service import sync_stages_from_positions

    result = sync_stages_from_positions(user_id=None)
    logger.info("watchlist stage sync: %s", result)
    return result


def job_watchlist_verifying_recovery(args: dict[str, Any]) -> dict[str, Any]:
    """K-26:repair hook-loss/terminal-task VERIFYING rows from committed facts."""
    from src.services.watchlist_stage_service import recover_verifying_watchlist

    return recover_verifying_watchlist(
        verified_limit=int(args.get("verified_limit", 500)),
        candidate_limit=int(args.get("candidate_limit", 500)),
        grace_seconds=int(args.get("grace_seconds", 2 * 60 * 60)),
    )


def job_review_due_scan(args: dict[str, Any]) -> dict[str, Any]:
    """B-5 盘后「plan review scan」(B-3 review_due_scan 扩·合并一趟):EXPIRED + T{N} 决策锚评估 +
    止损止盈 + recommendations evaluate;失败域隔离(每类各自 try/except、分类计数上报)。

    盘后跑(ts_daily_quotes 同步后 T+N 价可用);唯一入口 produce_review_due;job 内联(非 task handler)。
    """
    from src.services.trade_plan_review_service import scan_plan_reviews

    return scan_plan_reviews(limit=int(args.get("limit") or 500))


def job_action_queue_compensation(args: dict[str, Any]) -> dict[str, Any]:
    """K-25:从已提交报告/事件事实补偿即时 best-effort hook 的漏项。"""
    from src.services.action_queue_producers import compensate_action_queue

    return compensate_action_queue(
        report_limit=int(args.get("report_limit") or 500),
        event_limit=int(args.get("event_limit") or 1000),
    )


def job_mapping_validation_scan(args: dict[str, Any]) -> dict[str, Any]:
    """C-2 滚动全量映射验证(每周):per (topic,ts_code) 事件研究 → 不显著降权/DEMOTED·只降不升·同窗幂等。

    mapping 几百行×组级共享统计·轻查询 → job 内联;真库耗时归 Codex gate。
    """
    from src.services.mapping_validation_service import validate_all_mappings

    result = validate_all_mappings(window_days=int(args.get("window_days") or 365))
    logger.info("mapping validation scan: %s", result)
    return result


def job_theme_auto_propose(args: dict[str, Any]) -> dict[str, Any]:
    """C-4 子一主题自动生成(每周·修复车D MP-2):untagged 聚类 → LLM 提议 kind='AUTO' 待人工收养。

    首轮抽审已 PASS → 抽审闸解除、注册周级 job(护栏全在:聚类门槛/slug 四态硬去重/evidence
    确定性组装/AUTO 不可见);簇数少(≥5+共享锚过滤)→ 内联;无 LLM profile 诚实 skip。
    """
    from src.services.news.theme_auto_propose_service import run_theme_auto_propose

    kwargs: dict[str, Any] = {}
    if args.get("window_days"):
        kwargs["window_days"] = int(args["window_days"])
    result = run_theme_auto_propose(**kwargs)
    logger.info("theme auto propose: %s", result)
    return result


def job_investor_qa_scan(args: dict[str, Any]) -> dict[str, Any]:
    """C-1d 互动易问答(每周):映射在册 .SZ 票 2-step 拉取 + LLM 确认挂 0.8(收尾 C-1)。

    几百票 × ≥1s serial ≈ 十几分钟 → task queue 非内联(news.investor_qa_sync)。
    """
    return _enqueue_scheduler_task(
        task_type="news.investor_qa_sync",
        payload={},
        idempotency_key=f"scheduler:investor_qa_scan:{date.today().isoformat()}",
        max_retries=1,
        timeout_seconds=3600,
    )


def job_announcement_evidence_scan(args: dict[str, Any]) -> dict[str, Any]:
    """C-1c-i 公告提及证据(每周):非 DEMOTED 映射走链 A(insights→事件打标)·≥1 合格一次性挂 0.65。

    轻查询(marker 内存预跳·per-行小集聚合)→ job 内联;周六 21:00(C-1b 22:00 前·周日 C-2 前)。
    """
    from src.services.ops.announcement_evidence_service import run_announcement_evidence_scan

    return run_announcement_evidence_scan()


def job_ir_record_scan(args: dict[str, Any]) -> dict[str, Any]:
    """C-1c-ii 渠道 B(每周):拉投资者关系活动记录表(周窗增量·深+北)+ LLM 确认挂 0.8。

    量级≈百条/4 页/0.7s(比 C-0b 轻两个量级)→ job 内联;LLM profile 缺 → confirm 诚实 skip。
    """
    from src.services.ops.ir_record_service import run_ir_record_scan

    return run_ir_record_scan(days=int(args.get("days") or 7))


def job_news_cooccurrence_scan(args: dict[str, Any]) -> dict[str, Any]:
    """C-1b 新闻共现证据(每周):非 DEMOTED 映射数强链共现(≥0.82·roundup 守卫)·≥5 一次性挂 0.6。

    轻查询(marker 内存预跳·per-行小集聚合)→ job 内联;周六跑·周日 C-2 验证前。
    """
    from src.services.ops.news_cooccurrence_service import run_news_cooccurrence_scan

    return run_news_cooccurrence_scan()


def job_mapping_lifecycle_scan(args: dict[str, Any]) -> dict[str, Any]:
    """C-0f 生命周期(每周·C-2 验证后 1 小时):激活扫(PROPOSED→ACTIVE)+补升+归档扫(A 90 天/B 180 天)。

    轻 SQL 聚合+定点 UPDATE → job 内联;返回 激活/归档/仍影子 三栏统计(KICKOFF 收紧定参基线)。
    """
    from src.services.ops.mapping_lifecycle_service import run_mapping_lifecycle

    return run_mapping_lifecycle()


def job_targeted_news_sync(args: dict[str, Any]) -> dict[str, Any]:
    """A-3 盘后定向新闻全量:候选池∪持仓(全体用户并集·洞一)per-ts_code 定向拉(targeted_fetch 0.92)。

    东财节流 ≥1s/票·全量分钟级 → task queue 非内联;入池钩子(洞三)管单票增量、这里管兜底全量。
    """
    return _enqueue_scheduler_task(
        task_type="news.targeted_fetch",
        payload={"limit_per_code": int(args.get("limit_per_code") or 20)},
        idempotency_key=f"scheduler:targeted_news_sync:{date.today().isoformat()}",
        max_retries=1,
        timeout_seconds=3600,
    )


def job_rss_track_sync(args: dict[str, Any]) -> dict[str, Any]:
    """A-4 全球赛道 RSS 同步(108 源/12 赛道·走 news.incremental_sync task·非内联:108 源逐源超时最坏分钟级)。

    provider 内建:URL 去重/redline 合规过滤/失败隔离+全局熔断(>30%)/per-源健康+赛道 coverage。
    """
    return _enqueue_scheduler_task(
        task_type="news.incremental_sync",
        payload={"sources": ["rss_track"], "limit_per_source": int(args.get("limit_per_source") or 6)},
        idempotency_key=f"scheduler:rss_track_sync:{_scheduler_slot(int(args.get('interval_minutes') or 120))}",
        max_retries=1,
        timeout_seconds=3600,
    )


def job_concept_attribution_sync(args: dict[str, Any]) -> dict[str, Any]:
    """C-0b 概念板块落库(每周):四源种子集(mapping∪候选∪持仓∪热榜近N日)serial slist ≥1.5s/股。

    几百票 ≈ 半小时 → task queue 非内联;TTL 断点续跑(钉子一)兜中断;全市场周期档留后续。
    """
    return _enqueue_scheduler_task(
        task_type="market.concept_attribution_sync",
        payload={
            "ttl_days": int(args.get("ttl_days") or 7),
            "hot_days": int(args.get("hot_days") or 7),
        },
        idempotency_key=f"scheduler:concept_attribution_sync:{date.today().isoformat()}",
        max_retries=1,
        timeout_seconds=3600 * 2,
    )


def job_news_entity_disambiguation(args: dict[str, Any]) -> dict[str, Any]:
    """A-1 每日新闻实体 LLM 消歧(500/日预算·预算内先回扫近 3 天 ambiguous_unresolved 存量再消化新量)。

    不依赖交易日(新闻 7 天都有)→ 每天跑;LLM profile 缺 → handler 诚实 skip 不造假。
    没有这条 cron,0.55 歧义链接的消歧/回补永不发生(A-1-FIX follow-up ③)。
    """
    return _enqueue_scheduler_task(
        task_type="news.entity_disambiguation",
        payload={"daily_budget": int(args.get("daily_budget") or 500)},
        idempotency_key=f"scheduler:news_entity_disambiguation:{date.today().isoformat()}",
        max_retries=1,
        timeout_seconds=3600,
    )


def job_postmarket_risk_model(args: dict[str, Any]) -> dict[str, Any]:
    """盘后风险模型日度构建（独立 job）：风格暴露 / 因子收益 / 特异风险 / 协方差。

    独立于 research_snapshot_pipeline：RM 的 daily_backfill 走 bulk 路径读 raw ts_daily_quotes +
    ts_adj_factors + ts_daily_basic + financial_*（内存算收益），**不依赖 daily_returns**（pipeline 第5步
    产物），故无需挂进 pipeline、不吃其失败耦合与 9000s timeout。gate 仅需 synced datasets，全可见。
    """
    gate = _postmarket_followup_gate(
        {**args, "__expected_task": "risk_model.daily_backfill"},
        required_datasets=["daily", "daily_basic", "adj_factors"],
    )
    if not gate.get("should_queue"):
        return gate
    target = gate.get("target_trade_date")
    payload = {
        "start_date": target,
        "end_date": target,
        "max_units": int(args.get("max_units") or 1),
    }
    return _enqueue_scheduler_task(
        task_type="risk_model.daily_backfill",
        payload=payload,
        idempotency_key=f"scheduler:postmarket_risk_model:{gate.get('idempotency_suffix')}",
        max_retries=1,
        timeout_seconds=int(args.get("timeout_seconds") or 900),  # 据 RM 单日计时收紧（默认 900s）
    )


def job_postmarket_factor_history(args: dict[str, Any]) -> dict[str, Any]:
    """盘后因子历史 as-of 回填（独立 job）：B 路径 backfill_factor_history_asof 每日刷新 factor_history_asof
    面板（valuation/liquidity/momentum_20d/60d，PIT 无未来泄漏）。

    task#11 ②'（裁定 B 上调度）：factor_history_summary 的 IC/own-history 只读 source='factor_history_asof'(B);
    B 此前无调度（仅手动）→ 停旧日期 → IC 滞后。每日调度 B → IC 新鲜。B 是 momentum PIT 历史的设计正源、
    不退役,亦为 ① 删污染（factor_service 段）后的诚实 PIT 重填源。不依赖 daily_returns/pipeline,gate 仅需
    synced datasets（daily/daily_basic/adj_factors）。滚动窗 days_back 幂等 UPSERT 自愈漏日。
    """
    gate = _postmarket_followup_gate(
        {**args, "__expected_task": "factor.history_backfill"},
        required_datasets=["daily", "daily_basic", "adj_factors"],
    )
    if not gate.get("should_queue"):
        return gate
    target = gate.get("target_trade_date")
    days_back = max(int(args.get("days_back") or 0), 0)
    start_date = target
    if days_back and target:
        start_date = (date.fromisoformat(str(target)) - timedelta(days=days_back)).isoformat()
    payload = {
        "start_date": start_date,
        "end_date": target,
        "max_symbols": int(args.get("max_symbols") or 10000),
    }
    return _enqueue_scheduler_task(
        task_type="factor.history_backfill",
        payload=payload,
        idempotency_key=f"scheduler:postmarket_factor_history:{gate.get('idempotency_suffix')}",
        max_retries=1,
        timeout_seconds=int(args.get("timeout_seconds") or 3600),  # 待 Codex 单日计时收紧
    )


def job_postmarket_event_pipeline(args: dict[str, Any]) -> dict[str, Any]:
    """盘后事件链路：事件验证增量 -> 事件研究统计快照。"""
    gate = _postmarket_followup_gate(args, required_datasets=["daily", "adj_factors"])
    if not gate.get("should_queue"):
        return gate
    window_days = int(args.get("window_days") or 365)
    payload = {
        "event_validation": {
            "days": int(args.get("days") or 30),
            "limit": int(args.get("limit") or 3000),
            "max_symbols": int(args.get("max_symbols") or 500),
            "sync_quotes": bool(args.get("sync_quotes", False)),
            "force": bool(args.get("force", False)),
        },
        "event_study_snapshot": {"window_days": window_days, "force_refresh": True},
    }
    return _enqueue_scheduler_task(
        task_type="event.postmarket_pipeline",
        payload=payload,
        idempotency_key=f"scheduler:postmarket_event_pipeline:{gate.get('idempotency_suffix')}:{window_days}",
        max_retries=1,
        timeout_seconds=5400,
    )


def job_events_narrative_grouping(args: dict[str, Any]) -> dict[str, Any]:
    """盘后事件叙事分组：event_records 近窗按 (topic, event_type, 7 日窗) 分组 upsert event_narratives。

    /events/chains(K-4 契约·FE-5 市场页事件链)唯一数据源;slug upsert 幂等,重跑自愈。
    读 event_records(final_confidence 由 event validation 更新)→ 排 postmarket_event_pipeline
    (21:30 入队)之后;写面 = event_narratives 独占,盘后同窗任务无共享行写竞争。
    """
    return _enqueue_scheduler_task(
        task_type="events.narrative_grouping",
        payload={
            "limit": int(args.get("limit") or 500),
            "window_days": int(args.get("window_days") or 7),
        },
        idempotency_key=f"scheduler:events_narrative_grouping:{date.today().isoformat()}",
        max_retries=1,
        timeout_seconds=900,
    )


def job_llm_raw_capture_retention(args: dict[str, Any]) -> dict[str, Any]:
    """O-C RAWCAP 滚动保留:删 captured_at 超 retention(默认 90 天·env 可调)的取证原文。"""
    from src.services.llm.llm_raw_capture_service import purge_expired_captures

    deleted = purge_expired_captures(retention_days=args.get("retention_days"))
    logger.info("llm raw capture retention: deleted=%s", deleted)
    return {"deleted": deleted}


def job_postmarket_fundamental_incremental(args: dict[str, Any]) -> dict[str, Any]:
    """盘后财报准实时增量：VIP 按 ann_date 全市场拉取，逐股同步仅作显式 fallback。"""
    if not config_service.is_system_tushare_configured():
        logger.info("fundamental incremental sync skip: Tushare 未配置")
        return {"skipped": True, "reason": "Tushare missing"}
    user_id = args.get("user_id")
    account_id = args.get("account_id")
    sync_mode = str(args.get("sync_mode") or "vip_ann_date")
    target_date = _fundamental_target_date(
        args,
        allow_explicit_ann_date=sync_mode == "vip_ann_date",
    )
    payload: dict[str, Any] = {
        "sync_mode": sync_mode,
        "include_financial_indicator": bool(args.get("include_financial_indicator", True)),
        "include_income": bool(args.get("include_income", True)),
        "include_balance": bool(args.get("include_balance", True)),
        "include_cashflow": bool(args.get("include_cashflow", True)),
        "workers": args.get("workers"),
    }
    if sync_mode == "vip_ann_date":
        payload.update(
            {
                "ann_date": target_date,
                "start_ann_date": args.get("start_ann_date"),
                "end_ann_date": args.get("end_ann_date"),
            }
        )
    else:
        payload.update(
            {
                "ts_codes": args.get("ts_codes"),
                "user_id": user_id,
                "account_id": account_id,
                "max_symbols": int(args.get("max_symbols") or 300),
                "stale_days": int(args.get("stale_days") or 220),
                "lookback_days": int(args.get("lookback_days") or 460),
                "force": bool(args.get("force", False)),
            }
        )
    return _enqueue_scheduler_task(
        task_type="fundamental.incremental_sync",
        payload=payload,
        idempotency_key=(
            f"scheduler:postmarket_fundamental_incremental:{sync_mode}:{target_date}:"
            f"{user_id or 'system'}:{account_id or 'all'}"
        ),
        max_retries=1,
        timeout_seconds=7200,
    )

def job_data_catchup_once(args: dict[str, Any]) -> dict[str, Any]:
    """晚间自愈：根据本地数据边界补错过的近期增量任务。"""
    payload = {
        "max_market_days_back": int(args.get("max_market_days_back") or 60),
        "max_symbols": int(args.get("max_symbols") or 300),
        "include_news": bool(args.get("include_news", True)),
        "include_fundamentals": bool(args.get("include_fundamentals", True)),
        "include_followups": bool(args.get("include_followups", True)),
        "action_ids": args.get("action_ids"),
    }
    plan = build_data_catchup_plan(**{key: value for key, value in payload.items() if key != "action_ids"})
    if not plan.get("actions"):
        return {"skipped": True, "reason": "no_catchup_action_needed", "plan": plan}
    return _enqueue_scheduler_task(
        task_type="data.catchup_once",
        payload=payload,
        idempotency_key=str(plan.get("idempotency_key")),
        max_retries=1,
        timeout_seconds=14400,
    )


def job_factor_science_periodic_research(args: dict[str, Any]) -> dict[str, Any]:
    """半年/季度重研究触发器：只产证据审计，不自动改权重。"""
    today = date.today()
    target_months = args.get("target_months") or [5, 9, 11]
    return _enqueue_scheduler_task(
        task_type="factor_science.periodic_research",
        payload={
            "as_of": args.get("as_of"),
            "period_end": args.get("period_end"),
            "target_months": target_months,
            "coverage_threshold": float(args.get("coverage_threshold") or 0.95),
            "admission_audit_path": args.get("admission_audit_path"),
            "run_evaluation": bool(args.get("run_evaluation", True)),
            "factor_count": int(args.get("factor_count") or 461),
            "workers": int(args.get("workers") or 8),
        },
        idempotency_key=f"scheduler:factor_science_periodic_research:{today.year}:{today.month:02d}",
        max_retries=0,
        timeout_seconds=86400,
    )


def job_factor_direction_monitor(args: dict[str, Any]) -> dict[str, Any]:
    """Daily read-only factor-direction evidence snapshot; never wires execution."""

    target = args.get("as_of")
    return _enqueue_scheduler_task(
        task_type="factor.direction_monitor",
        payload={"as_of": target} if target else {},
        idempotency_key=f"scheduler:factor_direction_monitor:{target or date.today().isoformat()}",
        max_retries=1,
        timeout_seconds=900,
    )


def job_research_derived_freshness(args: dict[str, Any]) -> dict[str, Any]:
    """Publish latest-date/cardinality metrics for derived research tables."""

    del args
    return _enqueue_scheduler_task(
        task_type="research.derived_freshness",
        payload={},
        idempotency_key=f"scheduler:research_derived_freshness:{date.today().isoformat()}",
        max_retries=1,
        timeout_seconds=300,
    )


def job_stock_basic_sync(args: dict[str, Any]) -> dict[str, Any]:
    """每周一刷新 stock_basic。"""
    if not config_service.is_system_tushare_configured():
        logger.info("stock_basic sync skip: Tushare 未配置")
        return {"skipped": True, "reason": "Tushare missing"}
    list_status = args.get("list_status", "L")
    return sync_stock_basic(list_status=list_status)


# ---------------------------------------------------------------------------
# 新闻同步（V2 多源）
# ---------------------------------------------------------------------------


def job_intraday_telegraph_sync(args: dict[str, Any]) -> dict[str, Any]:
    """盘中电报同步（每 5 分钟 / 仅在 9:30-15:00 工作日内）。

    源：sina_roll（新浪 7×24 滚动）。
    通过 handler 内时间闸门控制：盘外触发会直接 skipped，避免污染电报流。
    """
    if not _is_intraday_window():
        return {"skipped": True, "reason": "outside intraday window"}
    sources = args.get("sources") or ["sina_roll"]
    limit = int(args.get("limit_per_source", 30))
    return _enqueue_scheduler_task(
        task_type="news.incremental_sync",
        payload={"sources": sources, "limit_per_source": limit, "days": int(args.get("days") or 1)},
        idempotency_key=f"scheduler:intraday_telegraph_sync:{_scheduler_slot(5)}",
        max_retries=1,
        timeout_seconds=900,
    )


def job_news_global_sync(args: dict[str, Any]) -> dict[str, Any]:
    """备用全球快讯同步（每 30 分钟，全天候）。

    源：eastmoney_global。常规调度已并入 ingest_global_news；
    该入口只保留给“只入库快讯、不跑事件工作流”的手动/备用场景。
    """
    sources = args.get("sources") or ["eastmoney_global"]
    limit = int(args.get("limit_per_source", 20))
    return _enqueue_scheduler_task(
        task_type="news.incremental_sync",
        payload={"sources": sources, "limit_per_source": limit, "days": int(args.get("days") or 1)},
        idempotency_key=f"scheduler:news_global_sync:{_scheduler_slot(30)}",
        max_retries=1,
        timeout_seconds=900,
    )


def job_cls_news_backup_sync(args: dict[str, Any]) -> dict[str, Any]:
    """财联社独立备份快讯（每 30 分钟 / 仅盘中窗口）。"""
    if not _is_intraday_window():
        return {"skipped": True, "reason": "outside intraday window"}
    interval_minutes = int(args.get("interval_minutes") or 30)
    limit = int(args.get("limit_per_source") or 30)
    return _enqueue_scheduler_task(
        task_type="news.incremental_sync",
        payload={"sources": ["cls"], "limit_per_source": limit, "days": 1},
        idempotency_key=f"scheduler:cls_news_backup_sync:{_scheduler_slot(interval_minutes)}",
        max_retries=0,
        timeout_seconds=900,
    )


def job_stock_news_sync(args: dict[str, Any]) -> dict[str, Any]:
    """个股新闻同步（盘前 08:30 / 盘后 15:30 各一次）。

    源：eastmoney_stock；股票池=持仓+自选+显式 ts_codes。
    调度任务只有在显式带 `user_id/account_id` 时读取账户持仓和账户自选；
    系统级任务不再从旧 Portfolio 推导私人股票池。
    """
    sources = ["eastmoney_stock"]
    limit = int(args.get("limit_per_source", 10))
    user_id = args.get("user_id")
    account_id = args.get("account_id")
    target = _stock_news_target_ts_codes(
        user_id=user_id,
        account_id=account_id,
        explicit_ts_codes=args.get("ts_codes"),
    )
    if not target["ts_codes"]:
        return {
            "skipped": True,
            "reason": "no holdings/watchlist/explicit ts_codes",
            "target_sources": target["sources"],
            "target_count": 0,
        }
    result = _enqueue_scheduler_task(
        task_type="news.incremental_sync",
        payload={
            "sources": sources,
            "limit_per_source": limit,
            "family_id": None,
            "user_id": user_id,
            "account_id": account_id,
            "portfolio_id": None,
            "ts_codes": target["ts_codes"],
            "days": int(args.get("days") or 3),
        },
        idempotency_key=(
            f"scheduler:stock_news_sync:{date.today().isoformat()}:"
            f"{'premarket' if datetime.now().hour < 12 else 'postmarket'}:{user_id or 'system'}:{account_id or 'all'}"
        ),
        max_retries=1,
        timeout_seconds=1800,
    )
    result["target_count"] = len(target["ts_codes"])
    result["target_sources"] = target["sources"]
    return result


def job_intraday_market_signal_sync(args: dict[str, Any]) -> dict[str, Any]:
    """盘中市场信号采样：热榜/行业资金流为默认轻采样，账户级个股资金流按需启用。"""
    if not _is_intraday_window():
        return {"skipped": True, "reason": "outside intraday window"}
    user_id = args.get("user_id")
    account_id = args.get("account_id")
    target = _stock_news_target_ts_codes(
        user_id=user_id,
        account_id=account_id,
        explicit_ts_codes=args.get("ts_codes"),
    )
    return _enqueue_scheduler_task(
        task_type="event.market_signal_sync",
        payload={
            "family_id": None,
            "user_id": user_id,
            "account_id": account_id,
            "portfolio_id": None,
            "ts_codes": target["ts_codes"],
            "include_hot": bool(args.get("include_hot", True)),
            "include_dragon_tiger": bool(args.get("include_dragon_tiger", False)),
            "include_industry_fund_flow": bool(args.get("include_industry_fund_flow", True)),
            "include_stock_fund_flow": bool(args.get("include_stock_fund_flow", False)),
            "include_capital_layer": bool(args.get("include_capital_layer", False)),
            "limit": int(args.get("limit") or 30),
        },
        idempotency_key=f"scheduler:intraday_market_signal_sync:{_scheduler_slot(int(args.get('slot_minutes') or 10))}",
        max_retries=1,
        timeout_seconds=900,
    )


def _stock_news_target_ts_codes(
    *,
    user_id: int | None,
    account_id: int | None,
    explicit_ts_codes: Any = None,
) -> dict[str, Any]:
    explicit = _normalize_ts_code_list(explicit_ts_codes)
    holdings: list[str] = []
    watchlist: list[str] = []
    if user_id is not None:
        holdings = _normalize_ts_code_list(
            account_workspace_service.list_position_ts_codes(int(user_id), account_id)
        )
        watchlist = _normalize_ts_code_list(
            list_watchlist_ts_codes(user_id=int(user_id), account_id=account_id)
        )
    merged: list[str] = []
    seen: set[str] = set()
    for code in [*holdings, *watchlist, *explicit]:
        if code not in seen:
            seen.add(code)
            merged.append(code)
    return {
        "ts_codes": merged,
        "sources": {
            "holdings": len(holdings),
            "watchlist": len(watchlist),
            "explicit": len(explicit),
        },
    }


def _normalize_ts_code_list(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, str):
        raw = [part.strip() for part in value.split(",")]
    else:
        raw = [str(part).strip() for part in value if part]
    return [code.upper() for code in raw if code]


def job_ingest_global_news(args: dict[str, Any]) -> dict[str, Any]:
    """V3 全球事件雷达：东财全球快讯 + GDELT + 巨潮入库并抽取/映射事件。"""
    return _enqueue_scheduler_task(
        task_type="news.event_ingest",
        payload={
            "sources": args.get("sources") or ["eastmoney_global", "gdelt", "cninfo"],
            "limit_per_source": int(args.get("limit_per_source", 20)),
            "news_limit": int(args.get("news_limit", 80)),
            "write_report": bool(args.get("write_report", False)),
            "family_id": None,
            "user_id": args.get("user_id"),
            "account_id": args.get("account_id"),
            "include_market_signals": bool(args.get("include_market_signals", True)),
            "validate_market": bool(args.get("validate_market", False)),
        },
        idempotency_key=f"scheduler:ingest_global_news:{_scheduler_slot(30)}",
        max_retries=1,
        timeout_seconds=1800,
    )


def job_daily_event_report(args: dict[str, Any]) -> dict[str, Any]:
    """每日全球事件驱动 A 股研报：盘后生成。"""
    return _enqueue_scheduler_task(
        task_type="report.event_driven",
        payload={
            "sources": args.get("sources") or ["eastmoney_global", "gdelt", "cninfo"],
            "limit_per_source": int(args.get("limit_per_source", 30)),
            "news_limit": int(args.get("news_limit", 150)),
            "write_report": True,
            "family_id": args.get("family_id"),
            "user_id": args.get("user_id"),
        },
        idempotency_key=f"scheduler:daily_event_report:{date.today().isoformat()}",
        max_retries=1,
        timeout_seconds=1800,
    )


def _enqueue_scheduler_task(
    *,
    task_type: str,
    payload: dict[str, Any],
    idempotency_key: str,
    max_retries: int = 0,
    timeout_seconds: int | None = None,
) -> dict[str, Any]:
    try:
        task = create_task_run(
            task_type=task_type,
            payload=payload,
            idempotency_key=idempotency_key,
            max_retries=max_retries,
            retry_delay_seconds=60,
            timeout_seconds=timeout_seconds,
        )
    except TaskConcurrencyConflict as exc:
        logger.info(
            "scheduler task skipped due to active canonical conflict task_type=%s existing_task_id=%s",
            task_type,
            exc.existing_task_id,
        )
        return {
            "queued": False,
            "skipped": True,
            "reason": "single_flight_conflict",
            "existing_task_id": exc.existing_task_id,
        }
    dispatch = None
    if task_run_should_dispatch(task):
        try:
            dispatch = enqueue_task_run(int(task["id"]))
        except Exception as exc:  # noqa: BLE001
            mark_task_failed(
                int(task["id"]),
                error_code="DISPATCH_FAILED",
                error_summary=str(exc),
            )
            logger.warning("scheduler task dispatch failed task_id=%s error=%s", task.get("id"), exc)
            return {
                "queued": False,
                "task": task,
                "dispatch": None,
                "error": str(exc),
            }
    reuse_reason = task_run_reuse_reason(task)
    return {
        "queued": not bool(reuse_reason),
        "skipped": bool(reuse_reason),
        "reason": reuse_reason,
        "existing_task_id": int(task["id"]) if reuse_reason and task.get("id") is not None else None,
        "task": task,
        "dispatch": dispatch,
    }


def job_task_queue_reaper(args: dict[str, Any]) -> dict[str, Any]:
    expired = reclaim_expired_task_runs(
        heartbeat_stale_minutes=int(args.get("heartbeat_stale_minutes") or 30),
        limit=int(args.get("limit") or 100),
    )
    stale = reclaim_stale_queued_task_runs(
        stale_minutes=int(args.get("stale_minutes") or 5),
        limit=int(args.get("limit") or 100),
    )
    dispatched: list[dict[str, Any]] = []
    failed: list[dict[str, Any]] = []
    retryable = [*expired["requeued"], *stale]
    for task in retryable:
        try:
            dispatched.append(enqueue_task_run(int(task["id"])))
        except Exception as exc:  # noqa: BLE001
            mark_task_failed(
                int(task["id"]),
                error_code="DISPATCH_FAILED",
                error_summary=str(exc),
            )
            failed.append({"task_id": int(task["id"]), "error": str(exc)})
    return {
        "scanned": len(retryable),
        "expired_requeued": len(expired["requeued"]),
        "expired_failed": len(expired["failed"]),
        "queued_redispatched": len(stale),
        "dispatched": len(dispatched),
        "failed": len(failed),
        "failures": failed,
    }


# ---------------------------------------------------------------------------
# 周末复盘
# ---------------------------------------------------------------------------


def job_data_source_health(args: dict[str, Any]) -> dict[str, Any]:
    """每天 06:00 ping 全部 13 个数据源 → data_source_health 表 → Settings 红绿灯。"""
    only = args.get("only_keys")
    return run_health_check(only_keys=only)


def job_lifecycle_retention(args: dict[str, Any]) -> dict[str, Any]:
    """Bounded terminal sync-unit cleanup plus read-only Timescale policy view."""
    cleanup = cleanup_terminal_sync_units(
        batch_size=args.get("batch_size"),
        max_batches=args.get("max_batches"),
        max_wall_seconds=args.get("max_wall_seconds"),
    )
    return {
        "sync_units": cleanup,
        "timescale_policies": timescale_policy_health(),
    }


def job_provider_health_snapshot(args: dict[str, Any]) -> dict[str, Any]:
    """Provider 运行健康快照：聚合 data_sync_units/task_runs/Tushare telemetry。"""
    window_minutes = int(args.get("window_minutes") or 1440)
    slot_minutes = int(args.get("slot_minutes") or 30)
    return _enqueue_scheduler_task(
        task_type="provider.health_snapshot",
        payload={
            "window_minutes": window_minutes,
            "force_refresh": bool(args.get("force_refresh", True)),
        },
        idempotency_key=f"scheduler:provider_health_snapshot:{_scheduler_slot(slot_minutes)}:{window_minutes}",
        max_retries=1,
        timeout_seconds=300,
    )


def job_system_health_snapshot(args: dict[str, Any]) -> dict[str, Any]:
    """系统健康汇总快照：复用 ops/data-quality 信号，append-only 留时间线。"""
    result = record_system_health_snapshot(hours=int(args.get("hours") or 24))
    snapshot = result.get("snapshot") or {}
    return {
        "snapshot_id": snapshot.get("id"),
        "status": result.get("status"),
        "reasons": result.get("reasons") or [],
    }


def job_alert_evaluation(args: dict[str, Any]) -> dict[str, Any]:
    """盘中预警规则评估：命中后写 alert_triggers/action_queue，并 best-effort 通知。"""
    slot_minutes = int(args.get("slot_minutes") or 5)
    return _enqueue_scheduler_task(
        task_type="alert.evaluation",
        payload={"limit": int(args.get("limit") or 500)},
        idempotency_key=f"scheduler:alert_evaluation:{_scheduler_slot(slot_minutes, _internal_scheduled_slot(args))}",
        max_retries=0,
        timeout_seconds=300,
    )


def job_macro_polymarket_sync(args: dict[str, Any]) -> dict[str, Any]:
    """全球宏观事件概率温度计：只读拉 Polymarket，绝不参与交易/决策。"""
    slot_minutes = int(args.get("slot_minutes") or 60)
    return _enqueue_scheduler_task(
        task_type="macro.polymarket_sync",
        payload={
            "category": args.get("category"),
            "limit": int(args.get("limit") or 100),
        },
        idempotency_key=f"scheduler:macro_polymarket_sync:{_scheduler_slot(slot_minutes)}:{args.get('category') or 'all'}",
        max_retries=1,
        timeout_seconds=600,
    )


def job_weekly_review(args: dict[str, Any]) -> dict[str, Any]:
    """周末复盘占位任务：把过去一周的报告链接合并成一个 weekly summary。"""
    since = (date.today() - timedelta(days=7)).isoformat()
    with db_role_context(DB_ROLE_BYPASS):
        with session_scope() as session:
            # tenant-ok: weekly scheduler builds a system-wide summary report and runs under bypass.
            rows = [
                dict(row)
                for row in session.execute(
                    text(
                        """
                        SELECT id, title, report_type, file_path, generated_at
                        FROM reports
                        WHERE generated_at >= CAST(:since AS timestamptz)
                          AND status <> 'RETRACTED'  -- 钉子1:退役报告不进周报聚合
                        ORDER BY id DESC
                        LIMIT 200
                        """
                    ),
                    {"since": since},
                )
                .mappings()
                .all()
            ]
    md_lines = [f"# 周度复盘 - {date.today().isoformat()}", ""]
    if not rows:
        md_lines.append("- 本周暂无报告记录。")
    else:
        for row in rows:
            md_lines.append(
                f"- [{row['report_type']}] {row['title']} (id={row['id']}, file={row.get('file_path')})"
            )
    content = "\n".join(md_lines)
    with db_role_context(DB_ROLE_BYPASS):
        record = save_report(
            report_type="weekly",
            title=f"周度复盘 - {date.today().isoformat()}",
            content_markdown=content,
            family_id=None,
            user_id=args.get("user_id"),
            account_id=args.get("account_id"),
            directory="weekly",
            filename_hint=f"weekly_{date.today().strftime('%Y%m%d')}",
        )
    return {"report_id": record["id"], "report_count": len(rows)}


# ---------------------------------------------------------------------------
# 注册入口
# ---------------------------------------------------------------------------


def register_default_jobs() -> list[str]:
    """注册一组默认任务。任务参数可通过 .env 控制（这里使用最小默认）。"""
    jobs = [
        # ----- 盘前 / 盘后报告 ------------------------------------------------
        JobDefinition(
            name="premarket_report",
            handler=job_premarket_report,
            description="盘前报告生成（含 LLM + 通知）",
            cron_hour=7,
            cron_minute=30,
            cron_weekdays=(0, 1, 2, 3, 4),
            skip_holidays=True,
            max_retries=1,
            args={"skip_llm": False, "skip_notify": False},
        ),
        JobDefinition(
            name="postmarket_quote_sync",
            handler=job_postmarket_quote_sync,
            description="交易日晚间全市场行情增量同步（A股 daily + daily_basic + ETF fund_daily；20:00 后判断是否缺当天数据）",
            cron_hour=20,
            cron_minute=0,
            cron_weekdays=(0, 1, 2, 3, 4),
            skip_holidays=True,
            max_retries=1,
            args={"days_back": 10, "min_sync_hour": 20},
        ),
        JobDefinition(
            name="postmarket_index_daily_sync",
            handler=job_postmarket_index_daily_sync,
            description="交易日晚间指数日线保鲜（benchmark 8 指数当日 bar；腾讯 fqkline 不封 IP）",
            cron_hour=20,
            cron_minute=20,
            cron_weekdays=(0, 1, 2, 3, 4),
            skip_holidays=True,
            max_retries=1,
            args={"days_back": 5},
        ),
        JobDefinition(
            name="zt_pool_archive",
            handler=job_zt_pool_archive,
            description="盘后涨停池归档(zt/zb/yesterday 三池当日快照 → ts_zt_pool·迁移 092·degraded 池诚实跳过)",
            cron_hour=17,
            cron_minute=0,
            cron_weekdays=(0, 1, 2, 3, 4),
            skip_holidays=True,
            max_retries=1,
            args={},
        ),
        JobDefinition(
            name="postmarket_dragon_tiger_seats",
            handler=job_postmarket_dragon_tiger_seats,
            description="交易日晚间龙虎榜席位（对当日上榜股拉买/卖席位落表；东财节流串行、~3-5min）",
            cron_hour=21,
            cron_minute=0,
            cron_weekdays=(0, 1, 2, 3, 4),
            skip_holidays=True,
            max_retries=1,
            args={},
        ),
        JobDefinition(
            name="data_ready_watcher",
            handler=job_data_ready_watcher,
            description="数据就绪 watcher(每 10 分钟·窗内锚股探针·命中即停·三集齐即提前触发研究链·定时任务保留兜底)",
            interval_seconds=10 * 60,
            args={},
        ),
        JobDefinition(
            name="action_queue_compensation",
            handler=job_action_queue_compensation,
            description="K-25 待办补偿（每 10 分钟从已提交 stock_analysis/event impact 事实只补缺）",
            interval_seconds=10 * 60,
            enabled=True,
            max_retries=1,
            args={"report_limit": 500, "event_limit": 1000},
        ),
        JobDefinition(
            name="watchlist_verifying_recovery",
            handler=job_watchlist_verifying_recovery,
            description="K-26 VERIFYING 自愈（报告事实推进 VERIFIED；终态失败/孤儿宽限恢复 CANDIDATE）",
            interval_seconds=10 * 60,
            enabled=True,
            max_retries=1,
            args={"verified_limit": 500, "candidate_limit": 500, "grace_seconds": 2 * 60 * 60},
        ),
        JobDefinition(
            name="morning_adj_factor_sync",
            handler=job_morning_adj_factor_sync,
            description="交易日晨间复权因子 T0 同步（09:25·Tushare 盘前即有当日 adj_factor·target=当日不继承 T-1 gate）",
            cron_hour=9,
            cron_minute=25,
            cron_weekdays=(0, 1, 2, 3, 4),
            skip_holidays=True,
            max_retries=1,
            args={},
        ),
        JobDefinition(
            name="postmarket_enrichment_sync",
            handler=job_postmarket_enrichment_sync,
            description="交易日晚间复权因子 + 日级资金流增量同步（当日补偿轮·target=当前 open trade date·只补缺口日期）",
            cron_hour=20,
            cron_minute=30,
            cron_weekdays=(0, 1, 2, 3, 4),
            skip_holidays=True,
            max_retries=1,
            args={"days_back_limit": 10, "min_ready_hour": 20},
        ),
        JobDefinition(
            name="postmarket_announcement_insights",
            handler=job_postmarket_announcement_insights,
            description="盘后公告解析增量（等待当日日线已到库后解析未处理 CNINFO 公告）",
            cron_hour=20,
            cron_minute=40,
            cron_weekdays=(0, 1, 2, 3, 4),
            skip_holidays=True,
            max_retries=1,
            args={"limit": 500, "min_ready_hour": 20},
        ),
        JobDefinition(
            name="postmarket_research_snapshot_pipeline",
            handler=job_postmarket_research_snapshot_pipeline,
            description="盘后研究快照链路（因子快照 -> 市场状态/风格 -> 数据覆盖快照 -> 个股覆盖摘要刷新）",
            cron_hour=21,
            cron_minute=0,
            cron_weekdays=(0, 1, 2, 3, 4),
            skip_holidays=True,
            max_retries=1,
            args={"max_symbols": 10000, "include_external": False, "min_ready_hour": 20},
        ),
        JobDefinition(
            name="postmarket_event_pipeline",
            handler=job_postmarket_event_pipeline,
            description="盘后事件链路（事件验证增量 -> 事件研究统计快照）",
            cron_hour=21,
            cron_minute=30,
            cron_weekdays=(0, 1, 2, 3, 4),
            skip_holidays=True,
            max_retries=1,
            args={"days": 30, "limit": 3000, "max_symbols": 500, "sync_quotes": False, "force": False, "window_days": 365, "min_ready_hour": 20},
        ),
        JobDefinition(
            name="watchlist_stage_sync",
            handler=job_watchlist_stage_sync,
            description="B-4 盘后 stage 兜底扫（当前态建仓→HOLDING/清仓→ARCHIVED·池外持仓建行·fill 锚;幂等自愈）",
            cron_hour=21,
            cron_minute=40,  # review_due_scan(21:45) 前——先追平 stage 再评估复盘
            cron_weekdays=(0, 1, 2, 3, 4),
            skip_holidays=True,
            max_retries=1,
            args={},
        ),
        JobDefinition(
            name="review_due_scan",
            handler=job_review_due_scan,
            description="B-5 盘后 plan review scan（EXPIRED+T{N} 决策锚评估+止损止盈+recommendations 一趟;失败域隔离分类计数;幂等重跑安全）",
            cron_hour=21,
            cron_minute=45,  # 盘后 ts_daily_quotes 已同步(20:00 链)·错峰 21:30 event pipeline
            cron_weekdays=(0, 1, 2, 3, 4),
            skip_holidays=True,
            max_retries=1,
            args={"limit": 500},
        ),
        JobDefinition(
            name="events_narrative_grouping",
            handler=job_events_narrative_grouping,
            description="盘后事件叙事分组（event_records 近窗 (topic,type,7日窗) 分组 upsert event_narratives·/events/chains 数据源·slug 幂等）",
            cron_hour=22,
            cron_minute=15,  # 排 event validation(21:30 pipeline)之后;错峰 22:00 fundamental/22:30 RM;写面 event_narratives 独占无共享行竞争
            cron_weekdays=(0, 1, 2, 3, 4),
            skip_holidays=True,
            max_retries=1,
            args={"limit": 500, "window_days": 7},
        ),
        JobDefinition(
            name="llm_raw_capture_retention",
            handler=job_llm_raw_capture_retention,
            description="O-C RAWCAP 滚动保留（删 captured_at 超期取证原文·默认 90 天·每日与交易日无关）",
            cron_hour=23,
            cron_minute=40,  # 错峰 23:00/23:20 盘后链尾;轻量索引删·非热路径
            cron_weekdays=(0, 1, 2, 3, 4, 5, 6),
            skip_holidays=False,
            max_retries=1,
            args={},
        ),
        JobDefinition(
            name="news_entity_disambiguation",
            handler=job_news_entity_disambiguation,
            description="A-1 新闻实体歧义 LLM 消歧（500/日预算·先回扫近 3 天存量;LLM profile 缺则诚实 skip;新闻无休 → 每天跑）",
            cron_hour=23,
            cron_minute=0,  # 错峰 postmarket_risk_model 22:30
            cron_weekdays=(0, 1, 2, 3, 4, 5, 6),
            skip_holidays=False,
            max_retries=1,
            args={"daily_budget": 500},
        ),
        JobDefinition(
            name="postmarket_risk_model",
            handler=job_postmarket_risk_model,
            description="盘后风险模型日度构建（独立 job；风格暴露/因子收益/特异风险/协方差；不依赖 daily_returns）",
            cron_hour=22,
            cron_minute=30,  # 错峰 pipeline 21:00 的 DB 争用；RM 用 PIT 财报、不必等 fundamental（22:00）
            cron_weekdays=(0, 1, 2, 3, 4),
            skip_holidays=True,
            max_retries=1,
            args={"max_units": 1, "min_ready_hour": 20, "timeout_seconds": 900},
        ),
        JobDefinition(
            name="postmarket_factor_history",
            handler=job_postmarket_factor_history,
            description="盘后因子历史 as-of 回填（独立 job；factor_history_asof PIT 面板每日刷新→IC 新鲜源 + ①删后重填正源）",
            cron_hour=23,
            cron_minute=0,  # 错峰 pipeline 21:00 / RM 22:30；B 不依赖 daily_returns、仅需 synced datasets
            cron_weekdays=(0, 1, 2, 3, 4),
            skip_holidays=True,
            max_retries=1,
            args={"days_back": 5, "max_symbols": 10000, "min_ready_hour": 20, "timeout_seconds": 3600},
        ),
        JobDefinition(
            name="factor_direction_monitor",
            handler=job_factor_direction_monitor,
            description="因子方向只读监控快照（实证方向、不可执行；数据不足时诚实 insufficient）",
            cron_hour=23,
            cron_minute=10,
            cron_weekdays=(0, 1, 2, 3, 4),
            skip_holidays=True,
            max_retries=1,
            args={},
        ),
        JobDefinition(
            name="research_derived_freshness",
            handler=job_research_derived_freshness,
            description="研究派生表最新日期与当日基数只读度量",
            cron_hour=23,
            cron_minute=15,
            cron_weekdays=(0, 1, 2, 3, 4),
            skip_holidays=True,
            max_retries=1,
            args={},
        ),
        JobDefinition(
            name="alert_evaluation",
            handler=job_alert_evaluation,
            description="盘中价格预警规则评估（命中写触发流水与待执行队列）",
            cron_hour=None,
            cron_minute=None,
            interval_seconds=5 * 60,
            cron_weekdays=(0, 1, 2, 3, 4),
            skip_holidays=True,
            active_time_windows=((dtime(9, 30), dtime(11, 30)), (dtime(13, 0), dtime(15, 0))),
            max_retries=0,
            args={"slot_minutes": 5, "limit": 500},
        ),
        JobDefinition(
            name="macro_polymarket_sync",
            handler=job_macro_polymarket_sync,
            description="全球宏观事件概率温度计（Polymarket 公开概率，只读，非投资依据）",
            interval_seconds=60 * 60,
            enabled=False,
            max_retries=1,
            args={"slot_minutes": 60, "limit": 100},
        ),
        JobDefinition(
            name="postmarket_fundamental_incremental",
            handler=job_postmarket_fundamental_incremental,
            description="财报准实时增量同步（VIP 按 ann_date 全市场拉四表；逐股仅 fallback）",
            cron_hour=22,
            cron_minute=0,
            cron_weekdays=(0, 1, 2, 3, 4, 5, 6),
            skip_holidays=False,
            max_retries=1,
            args={"sync_mode": "vip_ann_date"},
        ),
        JobDefinition(
            name="factor_science_periodic_research",
            handler=job_factor_science_periodic_research,
            description="因子科学定期重研究（coverage 门后运行 FS-PREP + 去重准入审计；只产证据）",
            cron_hour=23,
            cron_minute=20,
            cron_weekdays=(0,),
            skip_holidays=False,
            max_retries=0,
            args={"target_months": [5, 9, 11], "coverage_threshold": 0.95, "workers": 8},
        ),
        JobDefinition(
            name="data_catchup_once",
            handler=job_data_catchup_once,
            description="晚间数据自愈 catch-up（按本地数据边界补错过的近期增量任务）",
            cron_hour=23,
            cron_minute=0,
            cron_weekdays=(0, 1, 2, 3, 4),
            skip_holidays=False,
            max_retries=1,
            args={"max_market_days_back": 60, "max_symbols": 300, "include_news": True, "include_fundamentals": True, "include_followups": True},
        ),
        # ----- 新闻：电报 / 全球 / 个股 --------------------------------------
        JobDefinition(
            name="intraday_telegraph_sync",
            handler=job_intraday_telegraph_sync,
            description="盘中电报同步（sina_roll，每 5 分钟，仅 9:30-15:00 工作日内）",
            interval_seconds=5 * 60,
            enabled=False,
            args={"limit_per_source": 30},
        ),
        JobDefinition(
            name="news_global_sync",
            handler=job_news_global_sync,
            description="备用全球快讯同步（eastmoney_global，每 30 分钟，默认关闭；常规快讯已并入 ingest_global_news）",
            interval_seconds=30 * 60,
            enabled=False,
            args={"limit_per_source": 20},
        ),
        JobDefinition(
            name="cls_news_backup_sync",
            handler=job_cls_news_backup_sync,
            description="财联社独立备份快讯（每 30 分钟，仅 9:30-15:00 盘中窗口；失败不影响主源）",
            interval_seconds=30 * 60,
            enabled=True,
            max_retries=0,
            args={"limit_per_source": 30, "interval_minutes": 30},
        ),
        JobDefinition(
            name="mapping_validation_scan",
            handler=job_mapping_validation_scan,
            description="C-2 滚动映射验证（每周日·事件研究超额 t/一致率 → 不显著 ×0.8/floor 0.3 DEMOTED·只降不升·同窗幂等）",
            cron_hour=20,
            cron_minute=0,
            cron_weekdays=(6,),  # 周日·避开交易日盘后链
            skip_holidays=False,
            max_retries=1,
            args={"window_days": 365},
        ),
        JobDefinition(
            name="theme_auto_propose",
            handler=job_theme_auto_propose,
            description="C-4 子一主题自动生成（每周日 22:00·untagged 聚类→LLM 提议 AUTO 待收养·修复车D MP-2 注册）",
            cron_hour=22,
            cron_minute=0,
            cron_weekdays=(6,),  # 周日·C-2(20:00)/C-0f(21:00) 链后·簇 LLM 调用少内联可承受
            skip_holidays=False,
            max_retries=1,
        ),
        JobDefinition(
            name="investor_qa_scan",
            handler=job_investor_qa_scan,
            description="C-1d 互动易问答（每周六 20:30·巨潮 irm 2-step·覆盖 SZSE 沪市空缺·LLM 确认挂 0.8·task queue）",
            cron_hour=20,
            cron_minute=30,
            cron_weekdays=(5,),  # 周六·C-0b(20:00) 后·公告(21:00)/ir_record(21:30)/C-1b(22:00) 前
            skip_holidays=False,
            max_retries=1,
        ),
        JobDefinition(
            name="announcement_evidence_scan",
            handler=job_announcement_evidence_scan,
            description="C-1c-i 公告提及证据（每周六 21:00·链 A insights→事件打标·≥1 合格一次性挂 0.65）",
            cron_hour=21,
            cron_minute=0,
            cron_weekdays=(5,),  # 周六·C-0b(20:00) 后·C-1b(22:00) 前·周日 C-2/C-0f 前
            skip_holidays=False,
            max_retries=1,
        ),
        JobDefinition(
            name="ir_record_scan",
            handler=job_ir_record_scan,
            description="C-1c-ii IR 记录表（每周六 21:30·巨潮渠道 B·覆盖 SZ+BJ·LLM 确认挂 0.8·周窗增量）",
            cron_hour=21,
            cron_minute=30,
            cron_weekdays=(5,),  # 周六·C-0b(20:00)/公告(21:00) 后·C-1b(22:00) 前·周日 C-2 前
            skip_holidays=False,
            max_retries=1,
            args={"days": 7},
        ),
        JobDefinition(
            name="news_cooccurrence_scan",
            handler=job_news_cooccurrence_scan,
            description="C-1b 新闻共现证据（每周六 22:00·强链≥0.82+roundup 守卫·≥5 一次性挂 0.6·C-2 周日验证前）",
            cron_hour=22,
            cron_minute=0,
            cron_weekdays=(5,),  # 周六·C-0b(20:00) 后·周日 C-2/C-0f 前
            skip_holidays=False,
            max_retries=1,
        ),
        JobDefinition(
            name="mapping_lifecycle_scan",
            handler=job_mapping_lifecycle_scan,
            description="C-0f 映射生命周期（每周日 21:00·C-2 验证后·激活 PROPOSED→ACTIVE/补升/归档 A90·B180 天·三栏统计）",
            cron_hour=21,
            cron_minute=0,
            cron_weekdays=(6,),  # 周日·必须在 mapping_validation_scan(20:00) 之后读当周新鲜 verdict
            skip_holidays=False,
            max_retries=1,
        ),
        JobDefinition(
            name="targeted_news_sync",
            handler=job_targeted_news_sync,
            description="A-3 盘后定向新闻全量（候选池∪持仓 per-ts_code·targeted_fetch 0.92·东财节流 ≥1s/票）",
            cron_hour=21,
            cron_minute=10,  # 错峰 21:00 seats/research·21:30 event
            cron_weekdays=(0, 1, 2, 3, 4),
            skip_holidays=True,
            max_retries=1,
            args={"limit_per_code": 20},
        ),
        JobDefinition(
            name="rss_track_sync",
            handler=job_rss_track_sync,
            description="A-4 全球赛道 RSS 同步（108 源/12 赛道·每 2h·走 task queue;redline 过滤/熔断/per-源健康内建）",
            interval_seconds=2 * 60 * 60,  # 全球源无 A 股盘时限·2h 保鲜足够且不施压源站
            enabled=True,
            max_retries=1,
            args={"limit_per_source": 6, "interval_minutes": 120},
        ),
        JobDefinition(
            name="concept_attribution_sync",
            handler=job_concept_attribution_sync,
            description="C-0b 概念板块落库（周六·东财 slist 主源 ≥1.5s/股·F10 fallback·四源种子集·TTL 断点续跑·喂 C-0c）",
            cron_hour=20,
            cron_minute=0,
            cron_weekdays=(5,),  # 周六·概念慢变周刷(=TTL 7 天)·错开周日 mapping_validation_scan 与工作日盘后链
            skip_holidays=False,
            max_retries=1,
            args={"ttl_days": 7, "hot_days": 7},
        ),
        JobDefinition(
            name="intraday_market_signal_sync",
            handler=job_intraday_market_signal_sync,
            description="盘中市场信号采样（热榜 + 行业资金流；账户级个股资金流默认关闭）",
            interval_seconds=10 * 60,
            enabled=True,
            max_retries=1,
            args={
                "limit": 30,
                "slot_minutes": 10,
                "include_hot": True,
                "include_dragon_tiger": False,
                "include_industry_fund_flow": True,
                "include_stock_fund_flow": False,
                "include_capital_layer": False,
            },
        ),
        JobDefinition(
            name="ingest_global_news",
            handler=job_ingest_global_news,
            description="全球新闻雷达（东财全球快讯 + GDELT + 巨潮）+ 事件抽取 + A股映射",
            interval_seconds=30 * 60,
            enabled=True,
            max_retries=1,
            args={"limit_per_source": 20, "news_limit": 80, "write_report": False},
        ),
        JobDefinition(
            name="daily_event_report",
            handler=job_daily_event_report,
            description="每日全球事件驱动 A 股研报（含置信度 + 市场验证占位）",
            cron_hour=17,
            cron_minute=30,
            cron_weekdays=(0, 1, 2, 3, 4),
            skip_holidays=True,
            max_retries=1,
            args={"limit_per_source": 30},
        ),
        JobDefinition(
            name="stock_news_premarket_sync",
            handler=job_stock_news_sync,
            description="盘前个股新闻同步（eastmoney_stock，股票池=持仓+自选+显式 ts_codes）",
            cron_hour=8,
            cron_minute=30,
            cron_weekdays=(0, 1, 2, 3, 4),
            skip_holidays=True,
            max_retries=1,
            enabled=False,
            args={"limit_per_source": 10},
        ),
        JobDefinition(
            name="stock_news_postmarket_sync",
            handler=job_stock_news_sync,
            description="盘后个股新闻同步（eastmoney_stock，股票池=持仓+自选+显式 ts_codes）",
            cron_hour=15,
            cron_minute=30,
            cron_weekdays=(0, 1, 2, 3, 4),
            skip_holidays=True,
            max_retries=1,
            enabled=False,
            args={"limit_per_source": 10},
        ),
        # ----- 周末复盘 / 元数据 ---------------------------------------------
        JobDefinition(
            name="weekly_review",
            handler=job_weekly_review,
            description="周末复盘汇总",
            cron_hour=20,
            cron_minute=0,
            cron_weekdays=(5,),
            args={},
        ),
        JobDefinition(
            name="data_source_health",
            handler=job_data_source_health,
            description="数据源健康检查（13 源 ping → Settings 红绿灯，每天 06:00）",
            cron_hour=6,
            cron_minute=0,
            cron_weekdays=(0, 1, 2, 3, 4, 5, 6),
            skip_holidays=False,
            max_retries=1,
            args={},
        ),
        JobDefinition(
            name="lifecycle_retention",
            handler=job_lifecycle_retention,
            description="生命周期治理（同步单元保留清理 + Timescale policy 只读观测）",
            cron_hour=4,
            cron_minute=40,
            cron_weekdays=(0, 1, 2, 3, 4, 5, 6),
            skip_holidays=False,
            max_retries=1,
            args={
                "batch_size": 10_000,
                "max_batches": 10,
                "max_wall_seconds": 30,
            },
        ),
        JobDefinition(
            name="provider_health_snapshot",
            handler=job_provider_health_snapshot,
            description="Provider 运行健康快照（data_sync_units + task_runs + Tushare telemetry，每 30 分钟）",
            interval_seconds=30 * 60,
            enabled=True,
            max_retries=1,
            args={"window_minutes": 1440, "slot_minutes": 30, "force_refresh": True},
        ),
        JobDefinition(
            name="system_health_snapshot",
            handler=job_system_health_snapshot,
            description="系统健康汇总快照（data_quality + worker/queue/task/scheduler）",
            interval_seconds=system_health_config.SYSTEM_HEALTH_SNAPSHOT_INTERVAL_SECONDS,
            enabled=True,
            max_retries=0,
            args={"hours": 24},
        ),
        JobDefinition(
            name="task_queue_reaper",
            handler=job_task_queue_reaper,
            description="兜底重投 DB queued 但 broker 可能丢失的 task_runs（每 60 秒）",
            interval_seconds=60,
            enabled=True,
            max_retries=0,
            args={"stale_minutes": 5, "limit": 100},
        ),
        JobDefinition(
            name="stock_basic_sync",
            handler=job_stock_basic_sync,
            description="每周一刷新股票基础信息（含中文名/行业/上市状态）",
            cron_hour=6,
            cron_minute=30,
            cron_weekdays=(0,),
            skip_holidays=False,
            max_retries=1,
            args={"list_status": "L"},
        ),
    ]
    for job in jobs:
        register_job(job)
    return [j.name for j in jobs]
