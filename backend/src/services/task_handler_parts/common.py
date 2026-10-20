from __future__ import annotations

from datetime import date, datetime
from typing import Any, Callable

from src.infrastructure.task_execution_context import task_checkpoint
from src.infrastructure.provider_guard import ProviderLock, acquire_provider_lock
from src.services.ops.announcement_parser_service import (
    backfill_announcement_insights,
    upgrade_high_value_announcement_full_insights,
)
from src.services.providers.eastmoney_research_service import analyze_research_pdf
from src.services.ops.historical_research_service import (
    backfill_event_validation_history,
    backfill_historical_market_signals,
)
from src.services.market.market_data_service import (
    sync_holding_market_data,
)
from src.services.data_sync.data_backfill_execution_service import (
    FACTOR_SNAPSHOT_DEFAULT_CHUNK_SIZE,
    FACTOR_SNAPSHOT_DEFAULT_RSS_HARD_LIMIT_MB,
    FACTOR_SNAPSHOT_DEFAULT_RSS_SOFT_LIMIT_MB,
    NEWS_PROVIDER_DEFAULT_WINDOW_DAYS,
    backfill_adj_factors_for_universe,
    backfill_news_providers,
    recompute_factor_snapshot_for_code,
    recompute_factor_snapshots_for_universe,
)
from src.services.data_sync.data_catchup_plan_service import build_data_catchup_plan
from src.services.data_sync.data_sync_strategy_service import build_data_backfill_plan
from src.services.data_sync.data_coverage_snapshot_service import refresh_data_coverage_snapshot, get_data_coverage_snapshot
from src.services.data_sync.data_coverage_summary_service import refresh_data_coverage_summary
from src.services.data_sync.daily_returns_service import refresh_daily_returns
from src.services.factor.factor_validation_refresh_service import refresh_factor_validation_cache
from src.services.event.event_study_snapshot_service import refresh_event_study_stat_snapshot, get_event_study_stat_snapshot
from src.services.event.event_extractor_service import backfill_event_extraction_history
from src.services.event.event_narrative_service import run_event_narrative_grouping
from src.services.ops.provider_health_snapshot_service import refresh_provider_health_snapshot, get_provider_health_snapshot
from src.services.report.report_input_snapshot_service import refresh_report_input_snapshot, get_report_input_snapshot
from src.services.portfolio.portfolio_risk_snapshot_service import refresh_portfolio_risk_snapshot, get_portfolio_risk_snapshot
from src.services.account import account_workspace_service
from src.services import alert_rule_service
from src.services.ops import config_service
from src.services.market.market_backfill_service import (
    run_backfill_sync,
    run_incremental_sync,
    run_repair_sync,
)
from src.services.fundamental.fundamental_incremental_service import run_fundamental_incremental_sync
from src.services.fundamental.fundamental_incremental_service import run_fundamental_vip_ann_date_sync
from src.services.fundamental.fundamental_gap_backfill_service import run_fundamental_gap_backfill
from src.services.factor.factor_history_service import FACTOR_HISTORY_DEFAULT_CHUNK_DAYS, backfill_factor_history_asof
from src.services.factor.factor_science_research_service import run_factor_science_periodic_research
from src.services.factor.factor_zoo_service import run_factor_bench
from src.services.stock.quant_backtest_service import run_backtest
from src.services.account.shadow_account_service import run_shadow_account_analysis
from src.services.account.trade_journal_service import run_trade_journal_analysis
from src.services.factor.risk_model_service import run_risk_model_bulk_backfill, run_risk_model_daily_backfill
from src.services.market.market_signal_coverage_service import run_market_signal_backfill
from src.services.market.market_regime_service import refresh_market_regime_snapshot
from src.services.event.macro_event_probability_service import run_polymarket_sync
from src.services.news_service import sync_news
from src.services.news.news_theme_service import run_news_theme_tagging
from src.services.news.news_postprocess_service import backfill_news_postprocess
from src.services.event.signal_event_service import sync_market_signal_events
from src.services.data_sync.task_run_service import (
    is_task_cancellation_requested,
    mark_task_cancelled,
    update_task_progress,
)
from src.workflows.event_driven_news_workflow import run_event_driven_news_workflow
from src.workflows.premarket_workflow import run_premarket_workflow
from src.workflows.stock_analysis_workflow import run_stock_analysis_workflow


TaskHandler = Callable[[int, dict[str, Any]], dict[str, Any]]
NEWS_PROVIDER_BACKFILL_LOCK_TTL_SECONDS = 24 * 60 * 60


def _parse_date(value: Any) -> date | None:
    if value in (None, ""):
        return None
    if isinstance(value, date):
        return value
    for fmt in ("%Y-%m-%d", "%Y%m%d", "%Y/%m/%d"):
        try:
            return datetime.strptime(str(value), fmt).date()
        except ValueError:
            continue
    raise ValueError(f"invalid date: {value}")

def _task_progress_callback(task_id: int) -> Callable[[int, int, str], None]:
    def progress(current: int, total: int, stage: str) -> None:
        update_task_progress(
            task_id,
            stage=stage,
            progress_current=current,
            progress_total=total,
        )

    return progress

def _finalize_market_job(task_id: int, result: dict[str, Any]) -> dict[str, Any]:
    sync_job = result.get("sync_job") or {}
    status = str(sync_job.get("status") or "").upper()
    if status == "CANCELLED" or is_task_cancellation_requested(task_id):
        mark_task_cancelled(task_id, result=result)
        return {"cancelled": True, "result": result}
    if result.get("job_id") is None:
        return result
    if status != "DONE":
        raise RuntimeError(str(sync_job.get("error_message") or "market sync job failed"))
    fail_days = int(sync_job.get("fail_days") or 0)
    done_days = int(sync_job.get("done_days") or 0)
    total_days = int(sync_job.get("total_days") or 0)
    if fail_days or (total_days > 0 and done_days != total_days):
        raise RuntimeError(
            str(sync_job.get("error_message") or f"market sync incomplete: done={done_days} fail={fail_days} total={total_days}")
        )
    return result

__all__ = [name for name in globals() if not name.startswith("__")]
