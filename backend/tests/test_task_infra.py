from pathlib import Path
from datetime import date, datetime

import pytest

from src.services.data_sync.task_handlers import get_task_handler, known_task_types
import src.services.providers.eastmoney_research_service as eastmoney_research_service
import src.services.data_sync.data_incremental_schedule_service as data_incremental_schedule_service
import src.services.ops.historical_research_service as historical_research_service
import src.services.market.market_backfill_service as market_backfill_service
import src.services.market.market_validator_service as market_validator_service


def test_task_registry_exposes_smoke_task() -> None:
    assert "announcement.insights_backfill" in known_task_types()
    assert "data.catchup_once" in known_task_types()
    assert "data.coverage_snapshot" in known_task_types()
    assert "event.market_signal_backfill" in known_task_types()
    assert "event.market_signal_sync" in known_task_types()
    assert "event.extraction_backfill" in known_task_types()
    assert "event.postmarket_pipeline" in known_task_types()
    assert "event.study_snapshot" in known_task_types()
    assert "event.validation_backfill" in known_task_types()
    assert "factor.history_backfill" in known_task_types()
    assert "fundamental.incremental_sync" in known_task_types()
    assert "infra.smoke" in known_task_types()
    assert "market.backfill" in known_task_types()
    assert "market.holding_sync" in known_task_types()
    assert "market.incremental_sync" in known_task_types()
    assert "market.repair" in known_task_types()
    assert "market.research_snapshot_pipeline" in known_task_types()
    assert "market.signal_backfill" in known_task_types()
    assert "news.event_ingest" in known_task_types()
    assert "news.incremental_sync" in known_task_types()
    assert "news.postprocess_backfill" in known_task_types()
    assert "portfolio.risk_snapshot" in known_task_types()
    assert "provider.health_snapshot" in known_task_types()
    assert "report.event_driven" in known_task_types()
    assert "report.input_snapshot" in known_task_types()
    assert "report.premarket" in known_task_types()
    assert "report.stock_analysis" in known_task_types()
    assert "research.pdf_analysis" in known_task_types()
    assert get_task_handler("announcement.insights_backfill") is not None
    assert get_task_handler("data.catchup_once") is not None
    assert get_task_handler("data.coverage_snapshot") is not None
    assert get_task_handler("event.market_signal_backfill") is not None
    assert get_task_handler("event.market_signal_sync") is not None
    assert get_task_handler("event.extraction_backfill") is not None
    assert get_task_handler("event.postmarket_pipeline") is not None
    assert get_task_handler("event.study_snapshot") is not None
    assert get_task_handler("event.validation_backfill") is not None
    assert get_task_handler("factor.history_backfill") is not None
    assert get_task_handler("fundamental.incremental_sync") is not None
    assert get_task_handler("infra.smoke") is not None
    assert get_task_handler("market.backfill") is not None
    assert get_task_handler("market.holding_sync") is not None
    assert get_task_handler("market.incremental_sync") is not None
    assert get_task_handler("market.repair") is not None
    assert get_task_handler("market.research_snapshot_pipeline") is not None
    assert get_task_handler("market.signal_backfill") is not None
    assert get_task_handler("news.event_ingest") is not None
    assert get_task_handler("news.incremental_sync") is not None
    assert get_task_handler("news.postprocess_backfill") is not None
    assert get_task_handler("portfolio.risk_snapshot") is not None
    assert get_task_handler("provider.health_snapshot") is not None
    assert get_task_handler("report.event_driven") is not None
    assert get_task_handler("report.input_snapshot") is not None
    assert get_task_handler("report.premarket") is not None
    assert get_task_handler("report.stock_analysis") is not None
    assert get_task_handler("research.pdf_analysis") is not None


def test_task_queue_dispatch_uses_task_id_only() -> None:
    source = Path("src/infrastructure/task_queue.py").read_text(encoding="utf-8")

    assert "get_task_run(int(task_id))" in source
    assert "task_actor_for_queue" in source
    assert "actor.send(int(task_id))" in source
    assert "send_with_options" in source
    assert "time_limit=24 * 60 * 60 * 1000" in Path("src/workers/tasks.py").read_text(encoding="utf-8")
    assert "payload" not in source


def test_market_signal_backfill_supports_full_history_and_parallel_limits() -> None:
    route_source = Path("src/api/system_routes.py").read_text(encoding="utf-8")
    handler_source = Path("src/services/data_sync/task_handlers.py").read_text(encoding="utf-8") + "".join(q.read_text(encoding="utf-8") for q in sorted(Path("src/services/task_handler_parts").glob("*.py")))
    coverage_source = Path("src/services/market/market_signal_coverage_service.py").read_text(encoding="utf-8")
    tushare_source = Path("src/infrastructure/tushare_client.py").read_text(encoding="utf-8")

    assert "align_to_quote_history_start" in route_source
    assert "fund_flow_workers" in route_source
    assert "timeout_seconds=14400" in route_source
    assert "align_to_quote_history_start=bool(payload.get" in handler_source
    assert "get_system_tushare_parallel_workers" in handler_source
    assert "ThreadPoolExecutor" in coverage_source  # 叶子直接池·待并入 run_parallel_pool(ARCH backlog;并池前源串弱覆盖)
    assert "_shared_runtime_limiter" in tushare_source
    assert "_effective_min_interval" in tushare_source


def test_tushare_batch_sync_uses_unified_parallel_workers() -> None:
    market_data_source = Path("src/services/market/market_data_service.py").read_text(encoding="utf-8")
    # GFS-R1: market_backfill internals split into market_backfill_parts/ — audit the facade + parts.
    _mbf_parts = Path("src/services/market/market_backfill_parts")
    market_backfill_source = Path("src/services/market/market_backfill_service.py").read_text(encoding="utf-8") + "".join(
        p.read_text(encoding="utf-8") for p in sorted(_mbf_parts.glob("*.py"))
    )
    fundamental_source = Path("src/services/fundamental/fundamental_service.py").read_text(encoding="utf-8")
    task_source = Path("src/services/data_sync/task_handlers.py").read_text(encoding="utf-8") + "".join(q.read_text(encoding="utf-8") for q in sorted(Path("src/services/task_handler_parts").glob("*.py")))
    tushare_source = Path("src/infrastructure/tushare_client.py").read_text(encoding="utf-8")
    scheduler_source = Path("src/schedulers/jobs.py").read_text(encoding="utf-8")

    assert "config_service.get_system_tushare_parallel_workers" in market_data_source
    # bulk_backfill 并行分支已折入 run_parallel_pool(CONSOLIDATE-001 P3g);并发/收集等价见
    # tests/unit/test_market_data_bulk_pool_equiv.py(差分台)。ThreadPoolExecutor 仍在=holding-sync 直接池(本批只 bulk)。
    assert "run_parallel_pool(" in market_data_source
    assert "ThreadPoolExecutor" in market_data_source  # holding-sync 仍直接池·待后续叶子并池(ARCH backlog)
    assert "sync_holding_market_data(" in task_source
    assert "config_service.get_system_tushare_parallel_workers" in market_backfill_source
    assert "units = [(d, ds)" in market_backfill_source
    assert '"adj_factors": "ts_adj_factors"' in market_backfill_source
    assert '"stock_fund_flow_daily": "ts_stock_fund_flows"' in market_backfill_source
    assert "client.adj_factor_by_date(trade_date)" in market_backfill_source
    assert "client.moneyflow_by_date(trade_date)" in market_backfill_source
    from src.infrastructure.tushare_client import TushareClient  # 方法存在性:类导入
    assert hasattr(TushareClient, "adj_factor_by_date") and hasattr(TushareClient, "moneyflow_by_date")  # 改名/删除即红
    assert "postmarket_enrichment_sync" in scheduler_source
    assert "build_postmarket_enrichment_decision" in scheduler_source
    assert "sync_fundamentals_for_codes" in fundamental_source
    # 叶子已并入共享原语 run_parallel_pool(CONSOLIDATE-001 P3g);ThreadPoolExecutor 直接池已撤。
    # 并发/收集等价(input 序 / on_error 形 / max_workers)见 tests/unit/test_fundamental_pool_equiv.py(差分台)。
    assert "run_parallel_pool(" in fundamental_source
    assert "config_service.get_system_tushare_parallel_workers" in Path("src/services/market/market_signal_coverage_service.py").read_text(encoding="utf-8")


def test_ops_dashboard_tracks_tushare_telemetry_and_runtime_state() -> None:
    tushare_source = Path("src/infrastructure/tushare_client.py").read_text(encoding="utf-8")
    ops_source = Path("src/services/ops/ops_monitoring_service.py").read_text(encoding="utf-8")
    cache_source = Path("src/infrastructure/cache.py").read_text(encoding="utf-8")
    routes_source = Path("src/api/system_routes.py").read_text(encoding="utf-8")
    scheduler_source = Path("src/services/data_sync/scheduler_service.py").read_text(encoding="utf-8")

    assert "get_tushare_runtime_telemetry" in tushare_source
    assert "_record_tushare_call" in tushare_source
    assert "rate_wait_seconds_total" in tushare_source
    assert "a_stock:tushare:telemetry:recent" in tushare_source
    assert "CACHE_PREFIX" in cache_source
    from src.infrastructure.cache import get_or_set_json  # 存在性:import 成功即证(改名/删除即 ImportError 红)
    assert "redis_cache" in cache_source
    assert "cache_runtime_status" in cache_source
    # build_ops_dashboard 的**形状 + 缓存接线**契约已迁到行为 test tests/unit/test_ops_dashboard.py
    # (mock 6 入口 + use_cache 双路 → 断 16 顶层段齐 / 遥测·缓存·启动态透传 / 缓存 key+ttl=15)。
    # 此处只留:① section 内 SQL 读对表的**宽松源串**(C 类——哨兵下 section 降级、行为 test 够不到;
    # 真值/聚合"section 真读对表/数对"待 Codex real-DB 集成验、backlog);② helper 存在性 import。
    from src.infrastructure.llm_usage_meter import llm_usage_budget_summary  # 存在性:import 成功即证(改名/删除即 ImportError 红)
    from src.services.data_sync.scheduler_service import list_jobs  # 存在性:import 成功即证(改名/删除即 ImportError 红)
    from src.services.ops.ops_monitoring_service import _data_lag_summary  # 存在性:import 成功即证(改名/删除即 ImportError 红)
    assert "event_stock_impacts" in ops_source  # C:events section SQL 读 event_stock_impacts 表
    assert "ts_event_returns" in ops_source  # C:events section SQL 读 ts_event_returns 表
    assert "data_sync_progress" in ops_source  # C:sync section SQL 读 data_sync_progress 表
    assert "task_runs" in ops_source  # C:tasks section SQL 读 task_runs 表
    assert '"plan": sorted(plan' in ops_source  # C:scheduler plan 排序聚合
    from src.services.data_sync.scheduler_service import _next_run_at  # 存在性:import 成功即证(改名/删除即 ImportError 红)
    assert '"next_run_at"' in scheduler_source
    assert '"schedule_summary"' in scheduler_source
    assert '"/admin/ops/dashboard"' in routes_source
    assert "Depends(admin_user)" in routes_source[routes_source.index("def ops_dashboard") : routes_source.index("@router.get(\"/admin/timescale/reconciliation\"")]
    task_run_source = Path("src/services/data_sync/task_run_creation_service.py").read_text(encoding="utf-8")
    assert "TASK_LIST_REDIS_TTL_SECONDS = 5" in task_run_source
    assert "cache_key(" in task_run_source
    assert '"task_runs"' in task_run_source
    assert "created_by_user_id" in task_run_source[task_run_source.index("def list_task_runs") :]
    assert "use_cache=True" in Path("src/api/operations_routes.py").read_text(encoding="utf-8")


def test_data_coverage_snapshot_contract_is_registered() -> None:
    # 迁移 data_coverage_snapshots(rev 20260611_030) 的真库 schema 验见台账第2批 Codex gate(2026-06-29 全 PASS)——删冗余字符串 golden、降级 revision 指针。
    service_source = Path("src/services/data_sync/data_coverage_snapshot_service.py").read_text(encoding="utf-8")
    route_source = Path("src/api/system_routes.py").read_text(encoding="utf-8")
    task_source = Path("src/services/data_sync/task_handlers.py").read_text(encoding="utf-8") + "".join(q.read_text(encoding="utf-8") for q in sorted(Path("src/services/task_handler_parts").glob("*.py")))

    assert "build_data_sync_strategy_audit" in service_source
    assert "cache_key(\"data_coverage_snapshot\"" in service_source
    assert "DATA_COVERAGE_REDIS_TTL_SECONDS = 60" in service_source
    assert "get_or_set_json" in service_source
    assert "query_mode" in service_source
    assert "snapshot_hit" in service_source
    assert "coverage_issues" in service_source
    assert "actionable_gap_count" in service_source
    assert "coverage_interpretation" in service_source
    assert '"/admin/data-sync/coverage-snapshot"' in route_source
    assert '"/admin/data-sync/coverage-snapshot/async"' in route_source
    from src.services.data_sync.task_handlers import _data_coverage_snapshot_task  # 存在性:import 成功即证(改名/删除即 ImportError 红)
    assert get_task_handler("data.coverage_snapshot").__name__ == "_data_coverage_snapshot_task"


def test_event_study_snapshot_contract_is_registered() -> None:
    # 迁移 event_study_stat_snapshots(rev 20260611_031) 的真库 schema 验见台账第2批 Codex gate(2026-06-29 全 PASS)——删冗余字符串 golden、降级 revision 指针。
    service_source = Path("src/services/event/event_study_snapshot_service.py").read_text(encoding="utf-8")
    route_source = Path("src/api/system_routes.py").read_text(encoding="utf-8")
    task_source = Path("src/services/data_sync/task_handlers.py").read_text(encoding="utf-8") + "".join(q.read_text(encoding="utf-8") for q in sorted(Path("src/services/task_handler_parts").glob("*.py")))

    assert "ts_event_returns" in service_source
    assert "cache_key(\"event_study_stat_snapshot\"" in service_source
    assert "EVENT_STUDY_REDIS_TTL_SECONDS = 300" in service_source
    assert "get_or_set_json" in service_source
    assert "event_type" in service_source
    assert "market_signal_source" in service_source
    assert "announcement_type" in service_source
    assert "directional_win_rate" in service_source
    assert "snapshot_hit" in service_source
    assert '"/admin/events/study-snapshot"' in route_source
    assert '"/admin/events/study-snapshot/async"' in route_source
    from src.services.data_sync.task_handlers import _event_study_snapshot_task  # 存在性:import 成功即证(改名/删除即 ImportError 红)
    assert get_task_handler("event.study_snapshot").__name__ == "_event_study_snapshot_task"


def test_provider_health_snapshot_contract_is_registered() -> None:
    # 迁移 provider_health_snapshots(rev 20260611_032) 的真库 schema 验见台账第2批 Codex gate(2026-06-29 全 PASS)——删冗余字符串 golden、降级 revision 指针。
    service_source = Path("src/services/ops/provider_health_snapshot_service.py").read_text(encoding="utf-8")
    route_source = Path("src/api/system_routes.py").read_text(encoding="utf-8")
    task_source = Path("src/services/data_sync/task_handlers.py").read_text(encoding="utf-8") + "".join(q.read_text(encoding="utf-8") for q in sorted(Path("src/services/task_handler_parts").glob("*.py")))
    scheduler_source = Path("src/schedulers/jobs.py").read_text(encoding="utf-8")

    assert "get_tushare_runtime_telemetry" in service_source
    assert "data_sync_units" in service_source
    assert "task_runs" in service_source
    assert "PROVIDER_HEALTH_REDIS_TTL_SECONDS = 30" in service_source
    assert "provider_health_live_aggregate" in service_source
    assert "provider_health_snapshot" in service_source
    assert '"/admin/providers/health-snapshot"' in route_source
    assert '"/admin/providers/health-snapshot/async"' in route_source
    from src.services.data_sync.task_handlers import _provider_health_snapshot_task  # 存在性:import 成功即证(改名/删除即 ImportError 红)
    assert get_task_handler("provider.health_snapshot").__name__ == "_provider_health_snapshot_task"
    from src.schedulers.jobs import job_provider_health_snapshot  # 存在性:import 成功即证(改名/删除即 ImportError 红)
    assert 'task_type="provider.health_snapshot"' in scheduler_source
    assert 'name="provider_health_snapshot"' in scheduler_source
    assert "interval_seconds=30 * 60" in scheduler_source
    assert "scheduler:provider_health_snapshot" in scheduler_source


def test_system_health_snapshot_contract_is_registered() -> None:
    # 迁移 system_health_snapshots(rev 20260619_060) 的真库 schema 验见台账第2批 Codex gate(2026-06-29 全 PASS)——删冗余字符串 golden、降级 revision 指针。
    from src.infrastructure.schema import CORE_TABLES  # 表注册成员断言(替 '"x"' in schema_source 字符串 golden)
    service_source = Path("src/services/ops/system_health_service.py").read_text(encoding="utf-8")
    ops_source = Path("src/services/ops/ops_monitoring_service.py").read_text(encoding="utf-8")
    scheduler_source = Path("src/schedulers/jobs.py").read_text(encoding="utf-8")
    config_source = Path("src/config/system_health_config.py").read_text(encoding="utf-8")

    assert "system_health_snapshots" in CORE_TABLES
    from src.services.ops.system_health_service import record_system_health_snapshot  # 存在性:import 成功即证(改名/删除即 ImportError 红)
    from src.services.ops.system_health_service import emit_system_health_critical_event  # 存在性:import 成功即证(改名/删除即 ImportError 红)
    assert "fetch_one_returning" in service_source
    # 告警渠道是**行为**断言:见 test_system_health_service::test_record_system_health_snapshot_emits_structured_event_when_entering_critical
    # (断 emit 的 channels is None=走 env 默认渠道)。HARDENING 已把 channels=["local_log"]→None,源串断言过时 → 删(行为已 unit 覆盖)。
    assert "system_health.critical" in service_source
    assert 'dashboard["system_health"]' in ops_source
    from src.schedulers.jobs import job_system_health_snapshot  # 存在性:import 成功即证(改名/删除即 ImportError 红)
    assert 'name="system_health_snapshot"' in scheduler_source
    assert "SYSTEM_HEALTH_SNAPSHOT_INTERVAL_SECONDS" in scheduler_source
    assert "SYSTEM_HEALTH_SNAPSHOT_INTERVAL_SECONDS" in config_source


def test_llm_cost_guard_usage_metering_contract_is_registered() -> None:
    # 迁移 llm_usage_records(rev 20260619_061) 的真库 schema 验见台账第2批 Codex gate(2026-06-29 全 PASS)——删冗余字符串 golden、降级 revision 指针。
    from src.infrastructure.schema import CORE_TABLES  # 表注册成员断言(替 '"x"' in schema_source 字符串 golden)
    client_source = Path("src/infrastructure/llm_client.py").read_text(encoding="utf-8")
    meter_source = Path("src/infrastructure/llm_usage_meter.py").read_text(encoding="utf-8")
    config_source = Path("src/config/llm_cost_config.py").read_text(encoding="utf-8")
    domain_source = Path("src/config/domain_env.py").read_text(encoding="utf-8")

    assert "llm_usage_records" in CORE_TABLES
    assert "metering_context" in client_source
    assert "record_llm_usage" in client_source
    from src.infrastructure.llm_usage_meter import estimate_llm_cost  # 存在性:import 成功即证(改名/删除即 ImportError 红)
    from src.infrastructure.llm_usage_meter import check_llm_budget  # 存在性:import 成功即证(改名/删除即 ImportError 红)
    from src.infrastructure.llm_usage_meter import llm_usage_budget_summary  # 存在性:import 成功即证(改名/删除即 ImportError 红)
    assert "BUDGET_EXCEEDED" in meter_source
    assert "token_status" in meter_source
    assert "cost_status" in meter_source
    assert "LLM_COST_MODEL_PRICES_JSON" in config_source
    assert "LLM_COST_BUDGET_PER_DAY" in config_source
    assert "LLM_COST_BUDGET_PER_USER_DAY" in config_source
    assert "LLM_COST_BUDGET_PER_FEATURE_DAY" in config_source
    assert "src.config.llm_cost_config" in domain_source


def test_provider_guard_contract_preserves_existing_limiters() -> None:
    guard_source = Path("src/infrastructure/provider_guard.py").read_text(encoding="utf-8")
    tushare_source = Path("src/infrastructure/tushare_client.py").read_text(encoding="utf-8")
    eastmoney_source = Path("src/services/providers/eastmoney_client_service.py").read_text(encoding="utf-8")
    task_source = Path("src/services/data_sync/task_handlers.py").read_text(encoding="utf-8") + "".join(q.read_text(encoding="utf-8") for q in sorted(Path("src/services/task_handler_parts").glob("*.py")))

    assert "class ProviderLock" in guard_source
    from src.infrastructure.provider_guard import acquire_provider_lock  # 存在性:import 成功即证(改名/删除即 ImportError 红)
    from src.infrastructure.provider_guard import set_provider_cooldown  # 存在性:import 成功即证(改名/删除即 ImportError 红)
    from src.infrastructure.provider_guard import get_provider_cooldown  # 存在性:import 成功即证(改名/删除即 ImportError 红)
    from src.infrastructure.provider_guard import raise_if_provider_cooling  # 存在性:import 成功即证(改名/删除即 ImportError 红)
    assert "provider_guard_events" in guard_source
    assert "provider_guard_stats" in guard_source
    from src.infrastructure.tushare_client import _shared_runtime_limiter  # 存在性:import 成功即证(改名/删除即 ImportError 红)
    assert "_shared_runtime_limiter(" in tushare_source
    assert "get_provider_cooldown(\"tushare\", \"api_calls\")" in tushare_source
    assert "set_provider_cooldown(" in tushare_source
    assert "raise_if_provider_cooling(\"eastmoney\", \"json\")" in eastmoney_source
    assert "raise_if_provider_cooling(\"eastmoney\", \"bytes\")" in eastmoney_source
    assert "EASTMONEY_TRANSIENT_COOLDOWN_SECONDS = 45" in eastmoney_source
    assert "NEWS_PROVIDER_BACKFILL_LOCK_TTL_SECONDS" in task_source
    from src.services.data_sync.task_handlers import _acquire_news_provider_backfill_locks  # 存在性:import 成功即证(改名/删除即 ImportError 红)
    assert "acquire_provider_lock(" in task_source
    assert "provider_lock_active" in task_source


def test_report_input_snapshot_contract_is_registered() -> None:
    # 迁移 report_input_snapshots(rev 20260611_033) 的真库 schema 验见台账第2批 Codex gate(2026-06-29 全 PASS)——删冗余字符串 golden、降级 revision 指针。
    service_source = Path("src/services/report/report_input_snapshot_service.py").read_text(encoding="utf-8")
    route_source = Path("src/api/analytics_routes.py").read_text(encoding="utf-8")
    task_source = Path("src/services/data_sync/task_handlers.py").read_text(encoding="utf-8") + "".join(q.read_text(encoding="utf-8") for q in sorted(Path("src/services/task_handler_parts").glob("*.py")))

    assert "stock_report_input_snapshot" in service_source
    assert "REPORT_INPUT_REDIS_TTL_SECONDS = 60" in service_source
    assert "report_input_live_snapshot" in service_source
    assert "report_input_snapshot" in service_source
    assert '"/analytics/stocks/{ts_code}/report-input-snapshot"' in route_source
    assert "assert_account_owned" in route_source
    from src.services.data_sync.task_handlers import _report_input_snapshot_task  # 存在性:import 成功即证(改名/删除即 ImportError 红)
    assert get_task_handler("report.input_snapshot").__name__ == "_report_input_snapshot_task"


def test_portfolio_risk_snapshot_contract_is_registered() -> None:
    # 迁移 portfolio_risk_snapshots(rev 20260611_034) 的真库 schema 验见台账第2批 Codex gate(2026-06-29 全 PASS)——删冗余字符串 golden、降级 revision 指针。
    service_source = Path("src/services/portfolio/portfolio_risk_snapshot_service.py").read_text(encoding="utf-8")
    route_source = Path("src/api/analytics_routes.py").read_text(encoding="utf-8")
    task_source = Path("src/services/data_sync/task_handlers.py").read_text(encoding="utf-8") + "".join(q.read_text(encoding="utf-8") for q in sorted(Path("src/services/task_handler_parts").glob("*.py")))

    assert "analyze_portfolio_risk_exposure" in service_source
    assert "generate_position_suggestions" in service_source
    assert "PORTFOLIO_RISK_REDIS_TTL_SECONDS = 60" in service_source
    assert "portfolio_risk_live_snapshot" in service_source
    assert "portfolio_risk_snapshot" in service_source
    assert '"/analytics/portfolio/risk-snapshot"' in route_source
    assert "_account_scoped_overview" in route_source
    from src.services.data_sync.task_handlers import _portfolio_risk_snapshot_task  # 存在性:import 成功即证(改名/删除即 ImportError 红)
    assert get_task_handler("portfolio.risk_snapshot").__name__ == "_portfolio_risk_snapshot_task"


def test_scheduler_uses_postgres_advisory_lock() -> None:
    source = Path("src/services/data_sync/scheduler_service.py").read_text(encoding="utf-8")

    assert "pg_try_advisory_lock" in source
    assert "pg_try_advisory_xact_lock" not in source
    assert "pg_advisory_unlock" in source
    assert "SCHEDULER_ADVISORY_LOCK_ID" in source


def test_postmarket_incremental_decision_waits_for_evening_and_missing_datasets(monkeypatch) -> None:
    monkeypatch.setattr(
        data_incremental_schedule_service,
        "_latest_closed_trade_date",
        lambda today, exchange="SSE", lag_days=1: date(2026, 6, 10),
    )
    monkeypatch.setattr(
        data_incremental_schedule_service,
        "_open_trade_dates",
        lambda start, end, exchange="SSE": [date(2026, 6, 10)],
    )
    monkeypatch.setattr(
        data_incremental_schedule_service,
        "latest_dataset_dates",
        lambda datasets: {
            "daily": date(2026, 6, 9),
            "daily_basic": date(2026, 6, 10),
            "fund_daily": date(2026, 6, 8),
        },
    )

    early = data_incremental_schedule_service.build_postmarket_incremental_decision(
        now=datetime(2026, 6, 10, 16, 30),
        min_sync_hour=20,
    )
    assert early["should_queue"] is False
    assert early["reason"] == "before_evening_data_window"

    evening = data_incremental_schedule_service.build_postmarket_incremental_decision(
        now=datetime(2026, 6, 10, 20, 0),
        min_sync_hour=20,
    )
    assert evening["should_queue"] is True
    assert evening["payload"]["end_date"] == "2026-06-10"
    assert evening["payload"]["datasets"] == ["daily", "fund_daily"]


def test_postmarket_scheduler_jobs_use_data_readiness_gates() -> None:
    source = Path("src/schedulers/jobs.py").read_text(encoding="utf-8")

    assert "build_postmarket_incremental_decision" in source
    assert "before_evening_data_window" in Path("src/services/data_sync/data_incremental_schedule_service.py").read_text(encoding="utf-8")
    assert 'name="postmarket_quote_sync"' in source
    assert "cron_hour=20" in source[source.index('name="postmarket_quote_sync"') : source.index('name="postmarket_announcement_insights"')]
    assert "job_postmarket_announcement_insights" in source
    assert "job_postmarket_research_snapshot_pipeline" in source
    assert "job_postmarket_event_pipeline" in source
    assert "job_data_catchup_once" in source
    assert 'name="data_catchup_once"' in source
    assert 'task_type="data.catchup_once"' in source
    assert 'task_type="market.research_snapshot_pipeline"' in source
    assert 'task_type="event.postmarket_pipeline"' in source
    assert 'task_type="provider.health_snapshot"' in source
    assert 'name="postmarket_research_snapshot_pipeline"' in source
    assert 'name="postmarket_event_pipeline"' in source
    assert 'name="postmarket_data_coverage_snapshot"' not in source
    assert 'name="postmarket_event_study_snapshot"' not in source
    assert 'name="provider_health_snapshot"' in source
    assert "required_datasets=[\"daily\", \"daily_basic\", \"adj_factors\"]" in source
    assert '"sync_quotes": bool(args.get("sync_quotes", False))' in source
    # narrative wire 车(2026-07-11):events.narrative_grouping 盘后 cron 在册(排 event validation 之后)
    assert "job_events_narrative_grouping" in source
    assert 'name="events_narrative_grouping"' in source
    assert 'task_type="events.narrative_grouping"' in source


def test_news_scheduler_jobs_enqueue_task_runs_instead_of_inline_heavy_sync() -> None:
    source = Path("src/schedulers/jobs.py").read_text(encoding="utf-8")

    assert "from src.services.news_service import sync_news" not in source
    assert "run_event_driven_news_workflow" not in source
    assert 'task_type="news.incremental_sync"' in source
    assert 'task_type="news.event_ingest"' in source
    assert "scheduler:intraday_telegraph_sync" in source
    assert "scheduler:news_global_sync" in source
    assert "scheduler:stock_news_sync" in source
    assert "scheduler:ingest_global_news" in source
    assert "idempotency_key=f\"scheduler:ingest_global_news:{_scheduler_slot(30)}\"" in source
    assert '"sources": args.get("sources") or ["eastmoney_global", "gdelt", "cninfo"]' in source
    assert "常规快讯已并入 ingest_global_news" in source


def test_news_sync_async_route_and_task_payload_are_registered() -> None:
    route_source = Path("src/api/news_event_routes.py").read_text(encoding="utf-8")
    schema_source = Path("src/domain/schemas.py").read_text(encoding="utf-8")
    task_source = Path("src/services/data_sync/task_handlers.py").read_text(encoding="utf-8") + "".join(q.read_text(encoding="utf-8") for q in sorted(Path("src/services/task_handler_parts").glob("*.py")))

    assert '"/news/sync/async"' in route_source
    assert 'task_type="news.incremental_sync"' in route_source
    assert "created_by_user_id=user.id" in route_source
    assert "idempotency_key: str | None = None" in schema_source[schema_source.index("class NewsSyncRequest") :]
    from src.services.data_sync.task_handlers import _news_incremental_sync_task  # 存在性:import 成功即证(改名/删除即 ImportError 红)
    from src.services.data_sync.task_handlers import _news_event_ingest_task  # 存在性:import 成功即证(改名/删除即 ImportError 红)
    assert "sync_news(" in task_source
    assert "run_event_driven_news_workflow(" in task_source


def test_news_postprocess_backfill_task_and_admin_route_are_registered() -> None:
    route_source = Path("src/api/news_event_routes.py").read_text(encoding="utf-8")
    schema_source = Path("src/domain/schemas.py").read_text(encoding="utf-8")
    task_source = Path("src/services/data_sync/task_handlers.py").read_text(encoding="utf-8") + "".join(q.read_text(encoding="utf-8") for q in sorted(Path("src/services/task_handler_parts").glob("*.py")))
    service_source = Path("src/services/news/news_postprocess_service.py").read_text(encoding="utf-8")
    # 迁移 news_postprocess_indexes(rev 20260611_035) 的真库 schema 验见台账第2批 Codex gate(2026-06-29 全 PASS)——删冗余字符串 golden、降级 revision 指针。

    assert "class NewsPostprocessBackfillRequest" in schema_source
    assert "object_workers" in schema_source
    # NewsPostprocessBackfillRequest 的 Field 默认/边界(limit/object_limit/object_workers 的 default/ge/le)
    # 已迁行为 test tests/unit/test_news_postprocess_schema.py(实例化断默认 + 越界 ValidationError、真校验非字面量)。
    assert '"/news/postprocess/backfill/async"' in route_source
    assert "Depends(admin_user)" in route_source[route_source.index("def news_postprocess_backfill_async_api") :]
    assert 'task_type="news.postprocess_backfill"' in route_source
    assert "timeout_seconds=24 * 60 * 60" in route_source
    from src.services.data_sync.task_handlers import _news_postprocess_backfill_task  # 存在性:import 成功即证(改名/删除即 ImportError 红)
    assert "backfill_news_postprocess(" in task_source
    assert "limit=int(payload.get(\"limit\") or 20000)" in task_source
    assert "object_workers=int(payload[\"object_workers\"]) if payload.get(\"object_workers\") is not None else None" in task_source
    assert get_task_handler("news.postprocess_backfill").__name__ == "_news_postprocess_backfill_task"
    from src.services.news.news_postprocess_service import refresh_news_search_vectors_backfill  # 存在性:import 成功即证(改名/删除即 ImportError 红)
    from src.services.news.news_postprocess_service import backfill_news_versions_and_sources  # 存在性:import 成功即证(改名/删除即 ImportError 红)
    from src.services.news.news_postprocess_service import backfill_news_object_refs  # 存在性:import 成功即证(改名/删除即 ImportError 红)
    assert "ThreadPoolExecutor" in service_source  # 叶子直接池(news_postprocess)·待并入 run_parallel_pool(ARCH backlog;并池前源串弱覆盖)
    assert "min(int(workers or 1), 32)" in service_source
    assert "NEWS_POSTPROCESS_DEFAULT_LIMIT = 20000" in service_source
    assert "NEWS_POSTPROCESS_DEFAULT_OBJECT_LIMIT = 5000" in service_source
    assert "NEWS_POSTPROCESS_DEFAULT_OBJECT_WORKERS = 32" in service_source
    assert "backlog_empty_before_start" in service_source
    assert "postgres_news_writer_bulk" in service_source
    assert "mode\": \"bulk_sql_cte\"" in service_source
    assert "news_article_versions" in service_source
    assert "news_object_refs" in service_source


def test_intraday_market_signal_sync_uses_task_runs_with_light_defaults() -> None:
    source = Path("src/schedulers/jobs.py").read_text(encoding="utf-8")
    task_source = Path("src/services/data_sync/task_handlers.py").read_text(encoding="utf-8") + "".join(q.read_text(encoding="utf-8") for q in sorted(Path("src/services/task_handler_parts").glob("*.py")))
    route_source = Path("src/api/news_event_routes.py").read_text(encoding="utf-8")
    schema_source = Path("src/domain/schemas.py").read_text(encoding="utf-8")

    from src.schedulers.jobs import job_intraday_market_signal_sync  # 存在性:import 成功即证(改名/删除即 ImportError 红)
    assert 'task_type="event.market_signal_sync"' in source
    assert "scheduler:intraday_market_signal_sync" in source
    assert 'name="intraday_market_signal_sync"' in source
    assert "interval_seconds=10 * 60" in source
    assert '"include_hot": True' in source
    assert '"include_industry_fund_flow": True' in source
    assert '"include_stock_fund_flow": False' in source
    assert '"include_capital_layer": False' in source
    from src.services.data_sync.task_handlers import _event_market_signal_sync_task  # 存在性:import 成功即证(改名/删除即 ImportError 红)
    assert "sync_market_signal_events(" in task_source
    assert '"/events/sync-market-signals/async"' in route_source
    assert "class EventMarketSignalSyncRequest" in schema_source


def test_low_frequency_fundamental_incremental_sync_is_task_run_based() -> None:
    service_source = Path("src/services/fundamental/fundamental_incremental_service.py").read_text(encoding="utf-8")
    runner_source = Path("src/services/data_sync/unit_runner.py").read_text(encoding="utf-8")
    scheduler_source = Path("src/schedulers/jobs.py").read_text(encoding="utf-8")
    task_source = Path("src/services/data_sync/task_handlers.py").read_text(encoding="utf-8") + "".join(q.read_text(encoding="utf-8") for q in sorted(Path("src/services/task_handler_parts").glob("*.py")))
    event_task_source = Path("src/services/task_handler_parts/events.py").read_text(encoding="utf-8")
    route_source = Path("src/api/management_routes.py").read_text(encoding="utf-8")
    schema_source = Path("src/domain/schemas.py").read_text(encoding="utf-8")

    from src.services.fundamental.fundamental_incremental_service import list_fundamental_incremental_targets  # 存在性:import 成功即证(改名/删除即 ImportError 红)
    assert "account_positions" in service_source
    assert "watchlist" in service_source
    assert "AND account_id = :account_id" in service_source
    assert "event_stock_impacts" in service_source
    assert "sync_financial_indicator" in service_source
    assert "sync_income" in service_source
    assert "sync_balance_sheet" in service_source
    assert "sync_cashflow" in service_source
    assert "get_system_tushare_parallel_workers" in service_source
    from src.services.fundamental.fundamental_incremental_service import run_fundamental_vip_ann_date_sync  # 存在性:import 成功即证(改名/删除即 ImportError 红)
    assert "sync_fundamental_vip_dataset_by_ann_date" in service_source
    assert "disclosure_date_by_period" in service_source
    assert "fundamental-vip-ann-date:" in service_source
    assert "4 Tushare VIP calls per ann_date" in service_source
    assert "_latest_fundamental_dates_for_codes" in service_source
    assert "_A_SHARE_CODE_RE" in service_source
    assert "FROM stock_metadata m" in service_source
    # bounded claim-into-pool extracted to run_unit_claim_loop (CONSOLIDATE-001 P3d-1)
    assert "run_unit_claim_loop(" in service_source
    assert "capacity=worker_count * 2" in service_source
    assert "def fill_queue()" in runner_source
    assert "fill_ceiling - len(futures)" in runner_source
    assert "as_completed(list(futures))" in runner_source
    assert "max(1, min(int(workers), 16)) if workers is not None else config_service.get_system_tushare_parallel_workers()" in service_source
    assert "prepare_sync_units(" in service_source
    assert "claim_sync_units(" in service_source
    assert "reclaim_stale_units(" in service_source
    assert "mark_unit_ok(" in service_source
    assert "mark_unit_failed(" in service_source
    assert "fundamental-incremental:" in service_source
    assert '"planned_units"' in service_source
    from src.services.data_sync.task_handlers import _fundamental_incremental_sync_task  # 存在性:import 成功即证(改名/删除即 ImportError 红)
    assert "run_fundamental_vip_ann_date_sync(" in event_task_source
    assert "run_fundamental_incremental_sync(" in task_source
    assert "task_run_id=task_id" in task_source[task_source.index("def _fundamental_incremental_sync_task") :]
    assert 'task_type="fundamental.incremental_sync"' in route_source
    assert '"/fundamentals/incremental-sync/async"' in route_source
    assert '"/fundamentals/incremental-sync/targets"' in route_source
    assert "Depends(admin_user)" in route_source[route_source.index("def fundamental_incremental_targets_api") :]
    assert "class FundamentalIncrementalSyncRequest" in schema_source
    from src.schedulers.jobs import job_postmarket_fundamental_incremental  # 存在性:import 成功即证(改名/删除即 ImportError 红)
    assert 'task_type="fundamental.incremental_sync"' in scheduler_source
    assert 'name="postmarket_fundamental_incremental"' in scheduler_source
    assert '"sync_mode": sync_mode' in scheduler_source
    assert "cron_weekdays=(0, 1, 2, 3, 4)" in scheduler_source
    assert "scheduler:postmarket_fundamental_incremental" in scheduler_source


def test_news_provider_backfill_uses_bounded_parallelism_and_cninfo_cache() -> None:
    execution_source = Path("src/services/data_sync/data_backfill_execution_service.py").read_text(encoding="utf-8")
    handler_source = Path("src/services/data_sync/task_handlers.py").read_text(encoding="utf-8") + "".join(q.read_text(encoding="utf-8") for q in sorted(Path("src/services/task_handler_parts").glob("*.py")))
    plan_source = Path("src/services/data_sync/data_sync_strategy_service.py").read_text(encoding="utf-8")
    cninfo_source = Path("src/services/providers/cninfo_client_service.py").read_text(encoding="utf-8")
    unit_source = Path("src/services/data_sync/data_sync_unit_service.py").read_text(encoding="utf-8")
    runner_source = Path("src/services/data_sync/unit_runner.py").read_text(encoding="utf-8")
    # 迁移 data_sync_units(rev 20260610_027) 的真库 schema 验见台账第2批 Codex gate(2026-06-29 全 PASS)——删冗余字符串 golden、降级 revision 指针。
    ops_source = Path("src/services/ops/ops_monitoring_service.py").read_text(encoding="utf-8")

    # bounded parallelism lives in the shared run_parallel_pool primitive; the dead
    # _run_task_parallel adapter was pruned after the news cutover (CONSOLIDATE-001 P3e)
    assert "run_parallel_pool(" in execution_source  # 薄 wiring:execution 走共享原语
    # 共享原语 run_parallel_pool 的**行为**(按 worker_count 开池 + 每项一次 + 串行回退 + on_error 不炸整批)
    # 已迁行为 test tests/unit/test_unit_runner_parallel.py(替原 runner_source 的 ThreadPoolExecutor/max_workers 源串)。
    assert "NEWS_PROVIDER_MAX_WORKERS = 12" in execution_source
    assert "NEWS_PROVIDER_CLAIM_MULTIPLIER = 20" in execution_source
    assert "NEWS_PROVIDER_DEFAULT_WINDOW_DAYS = 90" in execution_source
    assert "CNINFO_PAGE_SIZE_LIMIT = 50" in execution_source
    from src.services.data_sync.data_backfill_execution_service import _split_cninfo_capped_unit  # 存在性:import 成功即证(改名/删除即 ImportError 红)
    assert "split_due_to_cninfo_page_cap" in execution_source
    assert "adaptive_split_units_added" in execution_source
    assert "claim_batch_size" in execution_source
    assert "release_running_units" in execution_source
    assert "reused_existing_group" in execution_source
    assert "prepare_sync_units(" in execution_source
    assert "mark_unit_skipped(" in execution_source
    # batch-drain claim loop extracted to run_unit_claim_loop (CONSOLIDATE-001 P3d-3);
    # news passes batch_cancel + on_batch_done (release-unprocessed) and keeps reclaim in-shell.
    assert "run_unit_claim_loop(" in execution_source
    assert 'rounds="batch_drain"' in execution_source
    assert "batch_cancel=True" in execution_source
    assert "claim_sync_units(" in runner_source
    assert "reclaim_stale_units(" in execution_source
    assert "dedup_similarity=False" in execution_source
    assert "process_downstream=False" in execution_source
    assert "track_batch=False" in execution_source
    assert 'write_mode="light"' in execution_source
    assert '"parallel_workers": worker_count' in execution_source
    assert "workers=int(payload.get(\"workers\") or 0) or None" in handler_source
    assert "NEWS_PROVIDER_DEFAULT_WINDOW_DAYS" in handler_source
    assert "task_run_id=task_id" in handler_source
    assert '"workers": None' in plan_source
    assert "@lru_cache(maxsize=6000)" in cninfo_source
    from src.services.providers.cninfo_client_service import resolve_cninfo_stock  # 存在性:import 成功即证(改名/删除即 ImportError 红)
    # 真抢占/幂等语义转 Codex real-DB gate(台账第4批·正确性 gate):claim 并发 SKIP LOCKED 不双 claim +
    # prepare 重复 idempotency_key DO NOTHING 不重不报错。idempotency_key 唯一约束第2批 Codex 已验存在,
    # 此处降宽松断关键 token(不锁完整串/列序、抗格式微调):
    assert "SKIP LOCKED" in unit_source
    assert "idempotency_key" in unit_source and "DO NOTHING" in unit_source
    assert "UNIT_BULK_CHUNK_SIZE = 5000" in unit_source
    assert "jsonb_to_recordset(CAST(:units AS jsonb))" in unit_source
    assert "jsonb_to_recordset(CAST(:items AS jsonb))" in unit_source
    from src.services.data_sync.data_sync_unit_service import reclaim_stale_units  # 存在性:import 成功即证(改名/删除即 ImportError 红)
    assert '"sync_units"' in ops_source


def test_cninfo_capped_unit_splits_into_child_windows(monkeypatch) -> None:
    import src.services.data_sync.data_backfill_execution_service as execution_service

    prepared_calls: list[dict] = []
    skipped_calls: list[dict] = []

    def fake_prepare_sync_units(*, group_key: str, units: list[dict], task_run_id: int | None = None) -> dict:
        prepared_calls.append({"group_key": group_key, "units": units, "task_run_id": task_run_id})
        return {"planned": len(units), "inserted": len(units)}

    def fake_mark_unit_skipped(unit_id: int, **kwargs) -> dict:
        skipped_calls.append({"unit_id": unit_id, **kwargs})
        return {"id": unit_id}

    monkeypatch.setattr(execution_service, "prepare_sync_units", fake_prepare_sync_units)
    monkeypatch.setattr(execution_service, "mark_unit_skipped", fake_mark_unit_skipped)

    split = execution_service._split_cninfo_capped_unit(
        group_key="news-provider:test",
        unit={"id": 100, "provider": "cninfo", "metadata": {}},
        unit_id=100,
        code="000001.SZ",
        win_start=date(2026, 1, 1),
        win_end=date(2026, 3, 31),
        fetched=50,
        rows_written=12,
        limit_per_source=50,
        page_cap=50,
        task_run_id=9,
    )

    assert split["planned"] == 2
    assert split["inserted"] == 2
    assert split["windows"] == [
        {"start_date": "2026-01-01", "end_date": "2026-02-14"},
        {"start_date": "2026-02-15", "end_date": "2026-03-31"},
    ]
    assert len(prepared_calls[0]["units"]) == 2
    assert prepared_calls[0]["units"][0]["metadata"]["split_reason"] == "cninfo_page_cap"
    assert skipped_calls[0]["reason"] == "split_due_to_cninfo_page_cap"
    assert skipped_calls[0]["rows_fetched"] == 50
    assert skipped_calls[0]["rows_written"] == 12

    no_split = execution_service._split_cninfo_capped_unit(
        group_key="news-provider:test",
        unit={"id": 101, "provider": "cninfo", "metadata": {}},
        unit_id=101,
        code="000001.SZ",
        win_start=date(2026, 1, 1),
        win_end=date(2026, 3, 31),
        fetched=49,
        rows_written=10,
        limit_per_source=50,
        page_cap=50,
        task_run_id=9,
    )
    assert no_split["planned"] == 0


def test_announcement_and_event_validation_backfills_are_resumable_units() -> None:
    # GFS-R2: announcement_parser internals split into announcement_parser_parts/ — audit facade + parts.
    _aps_parts = Path("src/services/ops/announcement_parser_parts")
    announcement_source = Path("src/services/ops/announcement_parser_service.py").read_text(encoding="utf-8") + "".join(
        p.read_text(encoding="utf-8") for p in sorted(_aps_parts.glob("*.py"))
    )
    event_extractor_source = Path("src/services/event/event_extractor_service.py").read_text(encoding="utf-8")
    event_query_source = Path("src/services/event_query_service.py").read_text(encoding="utf-8")
    # 迁移 event_extraction_backfill_indexes(rev 20260611_037) 的真库 schema 验见台账第2批 Codex gate(2026-06-29 全 PASS)——删冗余字符串 golden、降级 revision 指针。
    validator_source = Path("src/services/market/market_validator_service.py").read_text(encoding="utf-8")
    historical_source = Path("src/services/ops/historical_research_service.py").read_text(encoding="utf-8")
    handler_source = Path("src/services/data_sync/task_handlers.py").read_text(encoding="utf-8") + "".join(q.read_text(encoding="utf-8") for q in sorted(Path("src/services/task_handler_parts").glob("*.py")))
    schema_source = Path("src/domain/schemas.py").read_text(encoding="utf-8")
    research_route_source = Path("src/api/research_data_routes.py").read_text(encoding="utf-8")
    news_event_route_source = Path("src/api/news_event_routes.py").read_text(encoding="utf-8")

    assert "announcement-insights:" in announcement_source
    assert "prepare_sync_units(" in announcement_source
    assert "claim_sync_units(" in announcement_source
    assert "reclaim_stale_units(" in announcement_source
    assert "mark_unit_ok(" in announcement_source
    assert "mark_unit_failed(" in announcement_source
    assert "run_until_empty" in announcement_source
    assert "exclude_group_key=group_key" in announcement_source
    assert "after_news_id=after_news_id" in announcement_source
    assert "after_news_id: int | None = None" in event_query_source
    assert "WITH candidates AS" in event_query_source
    assert "ORDER BY a.id ASC" in event_query_source
    assert '"announcement_insights"' in announcement_source
    assert "workers: int = Field(default=8, ge=1, le=8)" in schema_source
    assert 'parse_mode: Literal["light_first", "light", "full"] = "light_first"' in schema_source
    assert 'full_pdf_policy: Literal["high_value_only", "all", "none"] = "high_value_only"' in schema_source
    assert "min_full_score: int = Field(default=70, ge=0, le=200)" in schema_source
    assert "run_until_empty: bool = True" in schema_source
    assert "max_rounds: int = Field(default=200, ge=1, le=1000)" in schema_source
    assert '"workers": payload.workers' in research_route_source
    assert '"parse_mode": payload.parse_mode' in research_route_source
    assert '"full_pdf_policy": payload.full_pdf_policy' in research_route_source
    assert '"run_until_empty": payload.run_until_empty' in research_route_source
    from src.services.event.event_extractor_service import backfill_event_extraction_history  # 存在性:import 成功即证(改名/删除即 ImportError 红)
    assert "event-extraction:" in event_extractor_source
    assert "ThreadPoolExecutor" in event_extractor_source  # 叶子直接池·待并入 run_parallel_pool(ARCH backlog;并池前源串弱覆盖)
    assert "as_completed" in event_extractor_source
    assert "prepare_sync_units(" in event_extractor_source
    # round-outer claim-drain extracted to run_unit_replan_loop (CONSOLIDATE-001 P3f-2)
    assert "run_unit_replan_loop(" in event_extractor_source
    assert 'reclaim="initial"' in event_extractor_source
    assert "release_claimed=" in event_extractor_source
    assert "mark_units_ok_bulk" in event_extractor_source
    assert "release_running_units" in event_extractor_source
    assert "list_unextracted_event_news_candidates(" in event_extractor_source
    assert "after_news_id=after_news_id" in event_extractor_source
    assert "exclude_group_key=None" in event_extractor_source
    assert "list_news_for_event_extraction_by_postgres_ids" in event_extractor_source
    assert "check_existing=False" in event_extractor_source or "mapping, False" in event_extractor_source
    assert "list_unextracted_event_news_candidates" in event_query_source
    assert "list_news_for_event_extraction_by_postgres_ids" in event_query_source
    assert "NOT EXISTS (" in event_query_source
    assert "data_sync_units u" in event_query_source
    assert "ORDER BY a.id ASC" in event_query_source
    assert "EventExtractionBackfillRequest" in schema_source
    assert "workers: int = Field(default=8, ge=1, le=16)" in schema_source
    assert 'task_type="event.extraction_backfill"' in news_event_route_source
    assert '"/events/backfill-extraction-history/async"' in news_event_route_source
    assert '"batch_size": payload.batch_size' in news_event_route_source
    assert "event-validation:" in validator_source
    assert "prepare_sync_units(" in validator_source
    # batch-drain claim loop extracted to run_unit_claim_loop (CONSOLIDATE-001 P3d-2)
    assert "run_unit_claim_loop(" in validator_source
    assert 'rounds="batch_drain"' in validator_source
    assert "mark_unit_skipped(" in validator_source
    assert '"event_market_validation"' in validator_source
    assert "days=days" in historical_source[historical_source.index("validate_event_impacts(") :]
    announcement_handler = handler_source[handler_source.index("def _announcement_insights_backfill_task") : handler_source.index("def _research_pdf_analysis_task")]
    event_handler = handler_source[handler_source.index("def _event_validation_backfill_task") : handler_source.index("def _event_market_signal_backfill_task")]
    assert "task_run_id=task_id" in announcement_handler
    assert "workers=int(payload.get(\"workers\") or 8)" in announcement_handler
    assert "parse_mode=str(payload.get(\"parse_mode\") or \"light_first\")" in announcement_handler
    assert "full_pdf_policy=str(payload.get(\"full_pdf_policy\") or \"high_value_only\")" in announcement_handler
    assert "min(int(workers), 8)" in announcement_source
    assert "claim_limit = max(worker_count, worker_count * 4)" in announcement_source
    assert "HIGH_VALUE_RULES" in announcement_source
    assert "LOW_VALUE_RULES" in announcement_source
    assert "metadata_only" in announcement_source
    assert "def run_light_batch" in announcement_source
    assert "bulk_upsert_announcement_insights_pg" in announcement_source
    assert "mark_units_ok_bulk" in announcement_source
    from src.services.ops.announcement_parser_service import ensure_report_announcement_insights  # 存在性:import 成功即证(改名/删除即 ImportError 红)
    assert "max_full_fetch" in announcement_source
    assert "parse_mode=\"full\"" in announcement_source
    from src.services.ops.announcement_parser_service import upgrade_high_value_announcement_full_insights  # 存在性:import 成功即证(改名/删除即 ImportError 红)
    assert "full PDF parse did not produce text" in announcement_source
    assert '"announcement.full_upgrade"' in handler_source
    assert "AnnouncementFullUpgradeRequest" in schema_source
    assert '"/analytics/announcement-insights/full-upgrade/async"' in research_route_source
    workflow_source = Path("src/workflows/stock_analysis_workflow.py").read_text(encoding="utf-8") + "".join(q.read_text(encoding="utf-8") for q in sorted(Path("src/workflows/stock_analysis").glob("*.py")))
    assert "ensure_report_announcement_insights" in workflow_source
    assert "announcement_fetch" in workflow_source
    assert "公告完整性与自动全文拉取" in workflow_source
    assert "run_until_empty=bool(payload.get(\"run_until_empty\", True))" in announcement_handler
    assert "max_rounds=int(payload.get(\"max_rounds\") or 200)" in announcement_handler
    assert "task_run_id=task_id" in event_handler
    extraction_handler = handler_source[handler_source.index("def _event_extraction_backfill_task") : handler_source.index("def _event_market_signal_backfill_task")]
    assert "backfill_event_extraction_history(" in extraction_handler
    assert "workers=int(payload.get(\"workers\") or 0) or None" in extraction_handler
    assert "run_until_empty=bool(payload.get(\"run_until_empty\", True))" in extraction_handler
    assert "max_rounds=int(payload.get(\"max_rounds\") or 200)" in extraction_handler


def test_scheduler_large_payload_truncation_keeps_valid_json() -> None:
    source = Path("src/services/data_sync/scheduler_service.py").read_text(encoding="utf-8")

    assert "JOB_RUN_PAYLOAD_MAX_BYTES" in source
    assert '"truncated": True' in source
    assert '"preview": payload' in source
    assert "CAST(:result_payload AS jsonb)" in source
    assert "json.dumps(result_payload, ensure_ascii=False, default=str)[:4000]" not in source


def test_factor_validation_query_is_bounded_for_large_history() -> None:
    source = Path("src/repositories/timescale_historical_validation_mixin.py").read_text(encoding="utf-8")

    assert "int(sample_limit) * 10" in source
    assert "300_000" in source
    # 参数化超时 guard:validation_rows 已从硬编码 'SET LOCAL ... 20s' 改 set_config('statement_timeout', :param)。
    # 宽松断两关键词(set_config + statement_timeout)、不锁完整串/值,抗格式微调;实际值已在 test_validation_rows_window 行为断。
    assert "set_config" in source and "statement_timeout" in source
    assert "1_000_000" not in source[source.index("def validation_rows") : source.index("def market_return_rows")]


def test_factor_history_backfill_is_asof_bulk_timescale() -> None:
    service_source = Path("src/services/factor/factor_history_service.py").read_text(encoding="utf-8")
    handler_source = Path("src/services/data_sync/task_handlers.py").read_text(encoding="utf-8") + "".join(q.read_text(encoding="utf-8") for q in sorted(Path("src/services/task_handler_parts").glob("*.py")))
    strategy_source = Path("src/services/data_sync/data_sync_strategy_service.py").read_text(encoding="utf-8")

    assert "FACTOR_HISTORY_SOURCE = \"factor_history_asof\"" in service_source
    assert "FACTOR_HISTORY_VERSION = \"factor_history_asof_v1_market_daily\"" in service_source
    assert "FACTOR_HISTORY_DEFAULT_CHUNK_DAYS = 120" in service_source
    assert "INSERT INTO ts_factor_snapshots" in service_source
    assert "FROM ts_daily_quotes q" in service_source
    assert "LEFT JOIN ts_adj_factors af" in service_source
    assert "LEFT JOIN ts_daily_basic db" in service_source
    # B writer 四列冲突键 + DISTINCT FROM 守卫的契约 canonical 在 test_factor_snapshots_source_filter
    # ::test_factor_history_writer_on_conflict_includes_source(含负向安全边界:旧三列/no-op source=EXCLUDED.source/
    # 死条件 DISTINCT 已无);真库幂等 + A/B 并存已 Codex B smoke 四门全过(task#11、台账)。此处删冗余源串。
    # 下两行安全边界(因子回填禁碰财报/事件表)严格保留:
    assert "financial_indicators" not in service_source
    assert "event_records" not in service_source
    from src.services.data_sync.task_handlers import _factor_history_backfill_task  # 存在性:import 成功即证(改名/删除即 ImportError 红)
    assert get_task_handler("factor.history_backfill").__name__ == "_factor_history_backfill_task"
    assert 'task_type="factor.history_backfill"' in strategy_source


def test_factor_history_summary_consumes_asof_snapshots_without_raw_rows() -> None:
    service_source = Path("src/services/factor/factor_history_summary_service.py").read_text(encoding="utf-8")
    route_source = Path("src/api/analytics_routes.py").read_text(encoding="utf-8")

    # source/query_version 常量已迁行为 test test_factor_history_summary(断 out["source"]/["query_version"] 字面量)。
    assert "get_factor_history_summary(" in service_source
    assert "ts_factor_snapshots" in service_source
    assert "list_factor_validation_daily_stats" in service_source
    assert "upsert_factor_validation_daily_stats" in service_source
    # per-factor market_percentile/own_history/effectiveness 形状已迁行为 test test_factor_history_summary
    # (mock 5-6 helper → 断 item 三键 + 罐头透传防误绿)。下行安全边界(无原始 daily 行)严格保留:
    assert "daily\": daily" not in service_source
    assert '"/analytics/stocks/{ts_code}/factor-history-summary"' in route_source


def test_llm_factor_summary_is_wired_into_report_inputs_and_prompt() -> None:
    input_source = Path("src/services/report/stock_report_input_service.py").read_text(encoding="utf-8")
    workflow_source = Path("src/workflows/stock_analysis_workflow.py").read_text(encoding="utf-8") + "".join(q.read_text(encoding="utf-8") for q in sorted(Path("src/workflows/stock_analysis").glob("*.py")))

    assert "get_factor_history_summary" in input_source
    assert '"factor_history_summary": factor_history' in input_source
    assert '"factor_history_confidence"' in input_source
    assert '"composite_market_percentile"' in input_source
    assert "compute_effectiveness_on_miss=False" in input_source

    assert "get_factor_history_summary" in workflow_source
    assert '"factor_history_summary": factor_history_summary' in workflow_source
    assert "## 历史因子验证摘要" in workflow_source
    assert "因子验证置信度下降" in workflow_source
    assert "compute_effectiveness_on_miss=False" in workflow_source


def test_backfill_none_years_uses_configured_default(monkeypatch) -> None:
    monkeypatch.setattr(market_backfill_service.settings, "tushare_token", "test-token")
    monkeypatch.setattr(market_backfill_service.settings, "market_backfill_years", 4)
    # B1 哨兵单拆(2026-07-10):纯逻辑测·mock 漏——run_backfill_sync 后来新增的两处 DB 配置读
    # (is_system_tushare_configured + get_system_tushare_runtime_config)→ 补桩留 unit
    # (token 已配语义与上面 settings setattr 一致·rpm 走 settings 回退同值)
    monkeypatch.setattr(
        market_backfill_service.config_service, "is_system_tushare_configured", lambda: True
    )
    monkeypatch.setattr(
        market_backfill_service.config_service, "get_system_tushare_runtime_config", lambda: {}
    )
    monkeypatch.setattr(market_backfill_service, "_running_job", lambda: None)
    monkeypatch.setattr(
        market_backfill_service,
        "_list_trade_dates",
        lambda start, end: [date(2026, 6, 5)],
    )
    monkeypatch.setattr(market_backfill_service, "_create_job", lambda *args: 77)
    monkeypatch.setattr(market_backfill_service, "_run_loop", lambda *args, **kwargs: None)
    monkeypatch.setattr(
        market_backfill_service,
        "get_job",
        lambda job_id: {"id": job_id, "status": "DONE"},
    )

    result = market_backfill_service.run_backfill_sync(
        years=None,
        end_date=date(2026, 6, 6),
        datasets=["daily"],
    )

    assert result["years"] == 4
    assert result["job_id"] == 77


def test_research_pdf_analysis_reports_progress_and_honors_cancel(monkeypatch) -> None:
    monkeypatch.setattr(
        eastmoney_research_service,
        "extract_research_pdf_text",
        lambda *args, **kwargs: {
            "path": "reports/research/test.pdf",
            "parser": "pypdf",
            "parser_available": True,
            "page_count": 2,
            "parsed_pages": 2,
            "text": "EPS 2026E 1.25",
            "warnings": [],
        },
    )
    monkeypatch.setattr(
        eastmoney_research_service,
        "parse_research_pdf_insights",
        lambda text: {
            "target_prices": [],
            "eps_forecasts": [{"metric": "eps", "year": 2026, "value": 1.25}],
            "net_profit_forecasts": [],
            "pe_forecasts": [],
            "has_structured_numbers": True,
        },
    )
    progress: list[tuple[int, int, str]] = []

    result = eastmoney_research_service.analyze_research_pdf(
        "TEST",
        progress_callback=lambda current, total, stage: progress.append((current, total, stage)),
        cancel_check=lambda: False,
    )

    assert progress[-1] == (3, 3, "done")
    assert result["insights"]["has_structured_numbers"] is True

    checks = iter([False, True])
    cancelled = eastmoney_research_service.analyze_research_pdf(
        "TEST",
        cancel_check=lambda: next(checks),
    )

    assert cancelled["cancelled"] is True
    assert cancelled["stage"] == "after extraction"


@pytest.mark.integration  # B1 哨兵单拆(2026-07-10):CONSOLIDATE 后 cancel 语义经真库 claim 链
# (prepare_sync_units/run_unit_claim_loop);纯逻辑 cancel 已由 test_unit_runner(原语)+
# test_unit_claim_loop(假件④)双层钉——本测残值=真库端到端壳,经 TEST_DATABASE_URL 总闸跑
def test_event_validation_honors_cancel_between_impacts(monkeypatch) -> None:
    monkeypatch.setattr(
        market_validator_service,
        "_load_candidate_impacts",
        lambda **kwargs: [{"id": 1}, {"id": 2}],
    )
    monkeypatch.setattr(
        market_validator_service,
        "validate_one_impact",
        lambda row: {"status": "skipped"},
    )
    checks = iter([False, True])
    progress: list[tuple[int, int, str]] = []

    result = market_validator_service.validate_event_impacts(
        progress_callback=lambda current, total, stage: progress.append((current, total, stage)),
        cancel_check=lambda: next(checks),
    )

    assert result["cancelled"] is True
    assert result["checked"] == 1
    assert progress[-1][0:2] == (1, 2)


def test_event_history_backfill_can_cancel_before_quote_sync(monkeypatch) -> None:
    monkeypatch.setattr(
        historical_research_service,
        "_candidate_impacts",
        lambda **kwargs: [
            {
                "ts_code": "000001.SZ",
                "event_time": date(2026, 6, 1),
                "created_at": date(2026, 6, 1),
            }
        ],
    )

    result = historical_research_service.backfill_event_validation_history(
        cancel_check=lambda: True,
    )

    assert result["cancelled"] is True
    assert result["symbols_considered"] == 1
    assert result["quote_results"] == []


# --- CONSOLIDATE-001 P2: task registry equivalence gate ---------------------
# Frozen snapshot of the task_type -> handler.__name__ mapping captured from the
# pre-refactor hand-maintained TASK_HANDLERS dict. The @register_task decorator
# registry must reproduce it item-for-item (diff vs frozen = empty); dispatch
# (get_task_handler) must resolve every type to the same handler.
_FROZEN_TASK_REGISTRY = {
    'alert.evaluation': '_alert_evaluation_task',
    'alert.watch_conditions_backfill': '_alert_watch_conditions_backfill_task',
    'announcement.full_upgrade': '_announcement_full_upgrade_task',
    'announcement.insights_backfill': '_announcement_insights_backfill_task',
    'data.catchup_once': '_data_catchup_once_task',
    'data.coverage_snapshot': '_data_coverage_snapshot_task',
    'data.coverage_summary_refresh': '_data_coverage_summary_refresh_task',
    'data.historical_backfill_once': '_data_historical_backfill_once_task',
    # 死码删车(2026-07-10):data_foundation.index_constituents_backfill / data_foundation.industry_pit_backfill /
    # data_history.daily_backfill 三 dormant 任务判死(FE-043 确认无 UI 触发·全史 0 runs·逃生门=C 型直调服务)
    'event.extraction_backfill': '_event_extraction_backfill_task',
    'event.market_signal_backfill': '_event_market_signal_backfill_task',
    'event.market_signal_sync': '_event_market_signal_sync_task',
    'event.postmarket_pipeline': '_postmarket_event_pipeline_task',
    'event.study_snapshot': '_event_study_snapshot_task',
    'event.validation_backfill': '_event_validation_backfill_task',
    'events.narrative_grouping': '_events_narrative_grouping_task',
    'factor.history_backfill': '_factor_history_backfill_task',
    'factor.direction_monitor': '_factor_direction_monitor_task',
    'factor.snapshot_backfill': '_factor_snapshot_backfill_task',
    'factor.snapshot_refresh': '_factor_snapshot_refresh_task',
    'factor.validation_refresh': '_factor_validation_refresh_task',
    'factor_science.periodic_research': '_factor_science_periodic_research_task',
    'fundamental.gap_backfill': '_fundamental_gap_backfill_task',
    'fundamental.incremental_sync': '_fundamental_incremental_sync_task',
    'infra.smoke': '_smoke_task',
    'macro.polymarket_sync': '_macro_polymarket_sync_task',
    'market.adj_factor_backfill': '_market_adj_factor_backfill_task',
    'market.backfill': '_market_backfill_task',
    'market.concept_attribution_sync': '_market_concept_attribution_sync_task',
    'market.daily_returns_refresh': '_daily_returns_refresh_task',
    'market.holding_sync': '_holding_market_sync_task',
    'market.incremental_sync': '_market_incremental_sync_task',
    'market.regime_snapshot': '_market_regime_snapshot_task',
    'market.repair': '_market_repair_task',
    'market.research_snapshot_pipeline': '_postmarket_research_snapshot_pipeline_task',
    'market.signal_backfill': '_market_signal_backfill_task',
    'news.entity_disambiguation': '_news_entity_disambiguation_task',
    'news.event_ingest': '_news_event_ingest_task',
    'news.incremental_sync': '_news_incremental_sync_task',
    'news.investor_qa_sync': '_news_investor_qa_sync_task',
    'news.postprocess_backfill': '_news_postprocess_backfill_task',
    'news.provider_backfill': '_news_provider_backfill_task',
    'news.targeted_fetch': '_news_targeted_fetch_task',
    'news.theme_tagging': '_news_theme_tagging_task',
    'portfolio.attribution_snapshot': '_portfolio_attribution_snapshot_task',
    'portfolio.risk_snapshot': '_portfolio_risk_snapshot_task',
    'provider.health_snapshot': '_provider_health_snapshot_task',
    'quant.backtest_run': '_quant_backtest_run_task',
    'quant.factor_bench': '_quant_factor_bench_task',
    'report.event_driven': '_report_event_driven_task',
    'report.input_snapshot': '_report_input_snapshot_task',
    'report.premarket': '_report_premarket_task',
    'report.stock_analysis': '_report_stock_analysis_task',
    'research.pdf_analysis': '_research_pdf_analysis_task',
    'research.derived_freshness': '_research_derived_freshness_task',
    'risk_model.bulk_backfill': '_risk_model_bulk_backfill_task',
    'risk_model.daily_backfill': '_risk_model_daily_backfill_task',
    'shadow_account.analyze': '_shadow_account_analyze_task',
    'trade_journal.analyze': '_trade_journal_analyze_task',
}


def test_task_registry_matches_frozen_snapshot_and_dispatch_is_equivalent() -> None:
    from src.services.task_handler_parts.registry import _REGISTRY

    actual = {task_type: handler.__name__ for task_type, handler in _REGISTRY.items()}
    # item-for-item equality: missing / extra / mismatch must all be empty.
    assert actual == _FROZEN_TASK_REGISTRY
    assert sorted(_FROZEN_TASK_REGISTRY) == known_task_types()
    for task_type, name in _FROZEN_TASK_REGISTRY.items():
        handler = get_task_handler(task_type)
        assert handler is not None and handler.__name__ == name


def test_register_task_rejects_duplicate() -> None:
    import pytest
    from src.services.task_handler_parts.registry import register_task

    with pytest.raises(ValueError):
        register_task("infra.smoke")(lambda task_id, payload: {})
