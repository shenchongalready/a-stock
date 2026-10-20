from __future__ import annotations

from src.services.task_handler_parts.common import *  # noqa: F403
from src.services.task_handler_parts.core import *  # noqa: F403
from src.services.task_handler_parts.market import *  # noqa: F403
from src.services.task_handler_parts.quant import *  # noqa: F403
from src.services.task_handler_parts.news import *  # noqa: F403
from src.services.task_handler_parts.events import *  # noqa: F403
from src.services.task_handler_parts.snapshots import *  # noqa: F403
from src.services.task_handler_parts.reports import *  # noqa: F403
from src.services.task_handler_parts.data_plans import *  # noqa: F403

# shim 块车(2026-07-10):原 51 行源码审计注释靶(51 行族)已删——源码审计测试
# 已改读 facade + task_handler_parts/*.py 拼接真源(test_task_infra 等·真实现在 parts)。

# Single registry populated by @register_task decorators in the modules imported above
# (CONSOLIDATE-001 P2): replaces the former literal dict + data_plans dual-dict + mutual assignment.
from src.services.task_handler_parts.registry import (  # noqa: E402
    _REGISTRY as TASK_HANDLERS,
    get_task_handler,
    known_task_types,
)

__all__ = ['_parse_date', '_task_progress_callback', '_finalize_market_job', '_smoke_task', '_alert_evaluation_task', '_alert_watch_conditions_backfill_task', '_holding_market_sync_task', '_market_incremental_sync_task', '_market_backfill_task', '_market_repair_task', '_market_adj_factor_backfill_task', '_market_signal_backfill_task', '_macro_polymarket_sync_task', '_factor_snapshot_backfill_task', '_factor_history_backfill_task', '_factor_science_periodic_research_task', '_factor_direction_monitor_task', '_quant_factor_bench_task', '_quant_backtest_run_task', '_trade_journal_analyze_task', '_shadow_account_analyze_task', '_risk_model_daily_backfill_task', '_risk_model_bulk_backfill_task', '_news_provider_backfill_task', '_acquire_news_provider_backfill_locks', '_news_incremental_sync_task', '_news_event_ingest_task', '_news_theme_tagging_task', '_events_narrative_grouping_task', '_news_postprocess_backfill_task', '_fundamental_incremental_sync_task', '_fundamental_gap_backfill_task', '_announcement_insights_backfill_task', '_announcement_full_upgrade_task', '_research_pdf_analysis_task', '_event_validation_backfill_task', '_event_extraction_backfill_task', '_event_market_signal_backfill_task', '_event_market_signal_sync_task', '_market_regime_snapshot_task', '_data_coverage_snapshot_task', '_event_study_snapshot_task', '_research_derived_freshness_task', '_run_pipeline_steps', '_postmarket_research_snapshot_pipeline_task', '_postmarket_event_pipeline_task', '_provider_health_snapshot_task', '_report_input_snapshot_task', '_portfolio_risk_snapshot_task', '_report_premarket_task', '_report_stock_analysis_task', '_report_event_driven_task', '_data_historical_backfill_once_task', '_data_catchup_once_task', 'TASK_HANDLERS', 'known_task_types', 'get_task_handler']
