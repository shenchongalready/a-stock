/**
 * 运维 P2-8 MSW。FE-QA-FIX-MSW-MIRROR(2026-07-14):dashboard/scheduler/notifications/instruments/
 * audit/llm-calls/tushare/sessions 逐字段镜像真 shape(依据 docs/audits/FE-QA-MSW-MIRROR-real-shapes-20260714.txt);
 * data-sources/data-sync 未入本轮 dump,维持批9 Codex 核形不动。值为样例、shape 为纪律。
 */

/** ① /admin/ops/dashboard 真巨型嵌套(照 dump 逐层;数组各 1-2 样本)。 */
export const opsDashboardFixture = {
  generated_at: "2026-07-14T13:40:00+08:00",
  window_hours: 24,
  cache_runtime: {
    available: true,
    prefix: "astock:",
    stats: { hit_count: "18240", set_count: "1204", last_event: "hit", miss_count: "312", last_key: "quote:600519.SH" },
  },
  startup_runtime: {
    generated_at: "2026-07-14T08:00:02+08:00",
    status_counts: { completed: 4 },
    steps: [
      { name: "reclaim_orphans", status: "completed", updated_at: "2026-07-14T08:00:02+08:00", started_at: "2026-07-14T08:00:01+08:00", finished_at: "2026-07-14T08:00:02+08:00", duration_ms: 820, result: { progress_reclaimed: 0, jobs_reclaimed: 0, task_runs_requeued: 1, task_runs_failed: 0 } },
    ],
  },
  tushare: {
    configured: true,
    source: "env",
    api_url: "https://api.tushare.pro",
    rate_per_minute: 500,
    min_interval_seconds: 0.12,
    effective_min_interval_seconds: 0.12,
    parallel_workers: 2,
    observed_rpm_last_60s: 42,
    utilization_pct_last_60s: 8.4,
    telemetry: {
      available: true,
      totals: { total_calls: 1840, success_calls: 1802, fail_calls: 30, cooldown_calls: 8, rate_wait_count: 64, rate_wait_seconds_total: 12.6, avg_latency_ms: 240, last_call_at: "2026-07-14T13:39:58+08:00", last_api_name: "daily", last_status: "success", last_error_at: "2026-07-14T09:12:00+08:00", last_error: "rate limited" },
      recent_calls: [{ ts: "2026-07-14T13:39:58+08:00", api_name: "daily", status: "success", latency_ms: 230, wait_seconds: 0, rows: 5234, error_message: "" }],
      last_60s: { calls: 42, success: 42, fail: 0, cooldown: 0, estimated_rpm: 42 },
    },
  },
  tasks: {
    active: [],
    status_counts: [{ status: "succeeded", count: 128 }, { status: "failed", count: 3 }],
    type_counts: [{ task_type: "stock_analysis", status: "succeeded", count: 36 }],
    recent_errors: [],
    recent: [
      { id: 3201, task_type: "premarket_brief", status: "succeeded", current_stage: "done", progress_current: 5, progress_total: 5, retry_count: 0, max_retries: 2, created_by_user_id: null, account_id: null, scheduled_at: "2026-07-14T08:00:00+08:00", started_at: "2026-07-14T08:00:03+08:00", finished_at: "2026-07-14T08:02:10+08:00", updated_at: "2026-07-14T08:02:10+08:00", error_code: null, error_summary: null },
    ],
  },
  worker: {
    heartbeats: {
      active_count: 1,
      workers: [{ key: "worker:hb:1", worker_id: "w-1", hostname: "mac-local", pid: 4321, event: "task_done", task_id: 3201, last_seen_at: "2026-07-14T13:39:50+08:00", age_seconds: 10, ttl_seconds: 120, active: true }],
      redis_available: true,
      stale_after_seconds: 120,
    },
    task_queue: { queue_status: [], recent_by_type: [{ task_type: "premarket_brief", status: "succeeded", count: 1 }], queued_total: 0, running_total: 0, stale_queued_total: 0 },
  },
  sync: {
    active_jobs: [],
    recent_jobs: [{ id: 88, job_type: "catch_up", datasets: "daily,adj_factor", start_date: "2026-07-11", end_date: "2026-07-14", status: "succeeded", total_days: 3, done_days: 3, fail_days: 0, total_rows: 15702, started_at: "2026-07-14T09:00:00+08:00", finished_at: "2026-07-14T09:04:00+08:00", error_message: null }],
    progress_counts: [{ dataset: "daily", status: "done", count: 3, rows_synced: 15702 }],
    recent_progress_errors: [{ dataset: "moneyflow", trade_date: "2026-07-11", status: "failed", rows_synced: 0, error_message: "provider timeout", updated_at: "2026-07-11T18:20:00+08:00" }],
    recent_progress: [{ dataset: "daily", trade_date: "2026-07-14", status: "done", rows_synced: 5234, error_message: "", updated_at: "2026-07-14T09:04:00+08:00" }],
  },
  sync_units: {
    status_counts: [{ status: "done", count: 240 }],
    group_counts: [{ group_key: "daily:tushare", dataset: "daily", provider: "tushare", status: "done", count: 240 }],
    recent_errors: [{ id: 91, task_run_id: 3188, group_key: "moneyflow:tushare", dataset: "moneyflow", provider: "tushare", entity_type: "market", entity_id: "ALL", window_start: "2026-07-11", window_end: "2026-07-11", status: "failed", attempt_count: 3, max_attempts: 3, error_code: "TIMEOUT", error_summary: "provider timeout", updated_at: "2026-07-11T18:20:00+08:00" }],
    recent: [{ id: 92, task_run_id: 3190, group_key: "daily:tushare", dataset: "daily", provider: "tushare", entity_type: "market", entity_id: "ALL", window_start: "2026-07-14", window_end: "2026-07-14", status: "done", attempt_count: 1, max_attempts: 3, rows_fetched: 5234, rows_written: 5234, updated_at: "2026-07-14T09:04:00+08:00" }],
  },
  market: {
    quote_min: "2020-01-02",
    quote_max: "2026-07-14",
    datasets: [{ dataset: "daily", earliest: "2020-01-02", latest: "2026-07-14", progress_rows: 5234 }],
    table_counts: [{ table_name: "quote_daily", earliest: "2020-01-02", latest: "2026-07-14", rows: 8200000, row_count_estimated: true }],
  },
  data_lag: {
    target_trade_date: "2026-07-14",
    freshness_target_end_date: "2026-07-14",
    rows: [{ dataset: "daily", label: "日线行情", table: "quote_daily", date_col: "trade_date", exists: true, latest: "2026-07-14", target: "2026-07-14", lag_days: 0, status: "ok", severity: "info", next_action: "" }],
    stale_count: 0,
    fail_count: 0,
  },
  data_quality_gate: {
    status: "WARN",
    rows: [
      {
        key: "moneyflow", dataset: "moneyflow", status: "STALE", latest_trade_date: "2026-07-11", target_trade_date: "2026-07-14", lag_days: 3,
        coverage: { expected: 3, present: 2, ratio: 0.67, missing_dates_sample: ["2026-07-11"] },
        reasons: ["lag 3d > warn 1d"],
        thresholds: { warn_after_days: 1, required_window_days: 30, min_coverage_ratio: 0.98, financial_freshness_window_days: 120 },
        lag_status: "stale", severity: "warn", label: "资金流", table: "moneyflow", date_col: "trade_date", target_kind: "trade_date", next_action: "catch_up",
        anomaly: { count: 0, by_column: {}, samples: [] },
      },
    ],
    stale_count: 1,
    missing_count: 0,
    anomaly_count: 0,
  },
  events: {
    status_counts: [{ status: "VALIDATED", count: 320 }],
    by_event_date: [{ event_date: "2026-07-14", status: "VALIDATED", count: 4 }],
    returns_by_horizon: [{ horizon_days: 5, count: 120, with_return: 118, avg_return_pct: "1.24" }],
  },
  scheduler: {
    status_counts: [{ status: "succeeded", count: 96 }],
    recent_runs: [{ id: 771, job_name: "premarket_brief", triggered_by: "cron", status: "succeeded", started_at: "2026-07-14T08:00:00+08:00", finished_at: "2026-07-14T08:02:10+08:00", latency_ms: 130000, attempt_count: 1, error_message: null }],
    recent_errors: [{ id: 762, job_name: "news_sentiment", triggered_by: "cron", status: "failed", started_at: "2026-07-13T13:15:00+08:00", finished_at: "2026-07-13T13:15:08+08:00", error_message: "HTTP 429" }],
    plan: [
      { name: "premarket_brief", description: "盘前简报生成", enabled: true, cron_hour: null, cron_minute: null, cron_weekdays: null, interval_seconds: 86400, skip_holidays: true, max_retries: 2, last_run_at: "2026-07-14T08:00:00+08:00", next_run_at: "2026-07-15T08:00:00+08:00", schedule_summary: "每交易日 08:00", args: { stale_minutes: 30, limit: 50 }, last_status: "succeeded", last_started_at: "2026-07-14T08:00:00+08:00", last_finished_at: "2026-07-14T08:02:10+08:00", last_latency_ms: 130000, last_skip_reason: null, last_result_summary: { queued: null, skipped: null, reason: null, target_trade_date: null, missing_datasets: null, stale_datasets: null } },
    ],
  },
  llm_cost: {
    status: "OK",
    governance_state: "ENFORCED",
    governance_label: "成本可见·预算生效",
    cost_precision: "estimate_base",
    cost_precision_note: "基准估算:官方基础价,未含中转倍率/缓存命中,量级参考非账单实值",
    currency: "USD",
    limits: { per_day: 20, per_user_day: 10, per_feature_day: 8 },
    today: { call_count: 128, budget_exceeded_count: 0, unknown_cost_count: 2, cost_est: 4.82 },
    features: [{ feature: "stock_analysis", call_count: 36, budget_exceeded_count: 0, unknown_cost_count: 0, cost_est: 2.1 }],
    recent_budget_exceeded: [],
    budget_touched: false,
  },
  system_health: {
    status: "WARN",
    reasons: ["数据质量门:moneyflow 滞后 3 天", "调度器近 24h 1 次失败"],
    signals: {
      data_quality: { status: "WARN", source_status: "OK", missing_count: 0, stale_count: 1, anomaly_count: 0 },
      worker: { status: "OK", heartbeats: { status: "OK", active_count: 1, redis_available: true }, task_queue: { status: "OK", queued_total: 0, running_total: 0, stale_queued_total: 0 } },
      tasks: { status: "OK", heartbeat: { status: "OK", stale_task_ids: [], unknown_heartbeat_count: 0 }, failures: { status: "OK", total: 131, failed: 3, failure_rate: 0.023, recent_error_count: 1 } },
      scheduler: { status: "WARN", recent_error_count: 1 },
      llm_cost: { status: "OK", budget_exceeded_count: 0, budget_touched: false },
      source_health: { status: "WARN", sustained_down: [], degraded: ["sina_minline"] },
    },
    thresholds: { queue_warn_depth: 50, queue_critical_depth: 200, stale_queued_critical: 10, running_heartbeat_stale_minutes: 10, failure_rate_warn: 0.1, failure_rate_critical: 0.3, failure_rate_min_tasks: 20 },
    generated_at: "2026-07-14T13:40:00+08:00",
  },
  redis_cache: { hit: true, key: "ops:dashboard:24", ttl_seconds: 30, elapsed_ms: 12 },
};

/** data-sources:批9 Codex 核(未入本轮 dump,不动)。 */
export const dataSourcesFixture = {
  last_checked_at: "2026-06-26 13:40",
  summary: { total: 4, healthy: 2 },
  results: [
    { source_key: "tushare_quote", label: "Tushare 行情", status: "异常", latency_ms: 0, endpoint: "/quote/realtime", error_message: "鉴权失败 401", last_success_at: "2026-06-25 09:10" },
    { source_key: "tushare_fina", label: "Tushare 基本面", status: "正常", latency_ms: 240, endpoint: "/fina/indicator", last_success_at: "2026-06-25 13:20" },
    { source_key: "news_cls", label: "新闻源(财联社)", status: "正常", latency_ms: 180, endpoint: "/news/feed", last_success_at: "2026-06-25 13:28" },
    { source_key: "dragon_tiger", label: "龙虎榜", status: "警告", latency_ms: 1100, endpoint: "/market/top-list", error_message: "响应慢 >1s", last_success_at: "2026-06-25 12:40" },
  ],
};

/** FE-050:coverage snapshot 真形(与 strategy.audit 同源;不含旧精确审计 history_baseline)。 */
export const dataSyncCoverageFixture = {
  generated_at: "2026-07-16T09:30:00+08:00",
  source_latest_date: "2026-07-15",
  query_version: "v1",
  snapshot_scope: "global",
  query_mode: "data_coverage_snapshot",
  status: "WARN",
  grade: "B",
  datasets: [
    { key: "daily_quote", covered: 5180, total: 5234 },
    { key: "fina_indicator", covered: 5010, total: 5234 },
  ],
  status_counts: { 正常: 2, 警告: 1, 延迟: 1 },
  action_counts: { none: 2, catch_up: 2 },
  coverage_issues: [{ key: "top_list", gap: 54 }],
  data_quality: { status: "WARN", grade: "B" },
  snapshot: { snapshot_hit: true, scope: "global", query_version: "v1", generated_at: "2026-07-16T09:30:00+08:00" },
};
/** FE-HANDOFF-054:coverage 尚未物化时 GET peek-only 真形;绝不在 GET 内同步重算。 */
export const dataSyncCoverageEmptyFixture = {
  snapshot: null,
  refresh_hint: "POST /admin/data-sync/coverage-snapshot/async",
};
const dataSyncPoliciesFixture = [
  { key: "daily_quote", label: "日线行情", table: "quote_daily", freshness_sla: "T+0 18:00", status: "正常" },
  { key: "fina_indicator", label: "财务指标", table: "fina_indicator", freshness_sla: "季度 +15d", status: "正常" },
  { key: "news_feed", label: "新闻资讯", table: "news", freshness_sla: "15 分钟", status: "警告" },
  { key: "top_list", label: "龙虎榜", table: "top_list", freshness_sla: "T+0 20:00", status: "延迟" },
];
export const dataSyncStrategyFixture = {
  policies: dataSyncPoliciesFixture,
  audit: dataSyncCoverageFixture,
  audit_available: true,
  audit_source: "coverage_snapshot",
  audit_generated_at: "2026-07-16T09:30:00+08:00",
  refresh_hint: "POST /admin/data-sync/coverage-snapshot/async",
};
export const dataSyncStrategyNullAuditFixture = {
  policies: dataSyncPoliciesFixture,
  audit: null,
  audit_available: false,
  audit_source: "coverage_snapshot",
  audit_generated_at: null,
  refresh_hint: "POST /admin/data-sync/coverage-snapshot/async",
};
export const coverageRefreshDispatchFixture = {
  task: { id: 5050, task_type: "data.coverage_snapshot", queue_name: "default", status: "queued", progress_current: 0, progress_total: 1, retry_count: 0 },
  dispatch: null,
};
export const coverageRefreshTaskRunningFixture = {
  id: 5050, task_type: "data.coverage_snapshot", status: "running", current_stage: "data coverage snapshot", progress_current: 0, progress_total: 1, error_summary: null, result: null,
};
export const coverageRefreshTaskDoneFixture = {
  id: 5050, task_type: "data.coverage_snapshot", status: "succeeded", current_stage: "data coverage snapshot done", progress_current: 1, progress_total: 1, error_summary: null,
  result: { source_latest_date: "2026-07-15", query_mode: "data_coverage_live_audit", status: "WARN", grade: "B", status_counts: { 正常: 2, 警告: 1, 延迟: 1 }, action_counts: { none: 2, catch_up: 2 } },
};

/** ② /scheduler/status 真形:{running, jobs[](interval/skip_holidays/max_retries/args·cron_* 可 null), advisory_lock{backend,lock_id,mode}}。 */
export const schedulerStatusFixture = {
  running: true,
  jobs: [
    { name: "premarket_brief", description: "盘前简报生成", enabled: true, cron_hour: 8, cron_minute: 0, cron_weekdays: [1, 2, 3, 4, 5], interval_seconds: null, skip_holidays: true, max_retries: 2, last_run_at: "2026-07-14T08:00:00+08:00", next_run_at: "2026-07-15T08:00:00+08:00", schedule_summary: "每交易日 08:00", args: { slot_minutes: 30, limit: 50 } },
    { name: "factor_ic_recalc", description: "因子 IC 回算", enabled: true, cron_hour: 2, cron_minute: 0, cron_weekdays: null, interval_seconds: null, skip_holidays: false, max_retries: 1, last_run_at: "2026-07-14T02:16:00+08:00", next_run_at: "2026-07-15T02:00:00+08:00", schedule_summary: "每日 02:00", args: {} },
    { name: "news_sentiment", description: "新闻情绪打分", enabled: true, cron_hour: null, cron_minute: null, cron_weekdays: [1, 2, 3, 4, 5], interval_seconds: 900, skip_holidays: true, max_retries: 3, last_run_at: "2026-07-14T13:25:00+08:00", next_run_at: "2026-07-14T13:40:00+08:00", schedule_summary: "每 15 分钟", args: { limit: 100 } },
    { name: "dragon_tiger_fetch", description: "龙虎榜抓取", enabled: false, cron_hour: 20, cron_minute: 0, cron_weekdays: [1, 2, 3, 4, 5], interval_seconds: null, skip_holidays: true, max_retries: 2, last_run_at: "2026-07-11T20:00:00+08:00", next_run_at: null, schedule_summary: "每交易日 20:00", args: {} },
  ],
  advisory_lock: { backend: "postgres", lock_id: 815051, mode: "session" },
};

/** /scheduler/runs(未入本轮 dump,不动)。 */
export const schedulerRunsFixture = [
  { id: 1, job_name: "盘前简报生成", status: "完成", started_at: "2026-06-25 08:30", finished_at: "2026-06-25 08:31", latency_ms: 42000, attempt_count: 1 },
  { id: 2, job_name: "因子 IC 回算", status: "完成", started_at: "2026-06-25 02:10", finished_at: "2026-06-25 02:16", latency_ms: 386000, attempt_count: 1 },
  { id: 3, job_name: "新闻情绪打分", status: "运行中", started_at: "2026-06-25 13:25", finished_at: null, latency_ms: 0, attempt_count: 1 },
  { id: 4, job_name: "龙虎榜抓取", status: "失败", started_at: "2026-06-25 12:40", finished_at: "2026-06-25 12:40", latency_ms: 8200, attempt_count: 3 },
];

/** ③ 通知真形:channels [{channel,enabled,target}](真枚举 channel=local_log·**无 status 字段**,旧中文渠道为臆造);
 * logs 全字段 {id,family_id,user_id,account_id,report_id,channel,title,target,status,error_message,response_payload,attempt_count,created_at}。
 * status 值域未入 dump(仅 shape),SUCCESS/FAILED 按后端惯例暂定,待真核抽验校正。 */
export const notificationChannelsFixture = [{ channel: "local_log", enabled: true, target: "logs/notifications.log" }];

// R2 ④:status 真值域 = OK | UNKNOWN_CHANNEL | DISABLED(Codex 真核校正,替暂定 SUCCESS/FAILED)。
export const notificationHistoryFixture = [
  { id: 1, family_id: null, user_id: 1, account_id: null, report_id: 901, channel: "local_log", title: "盘前简报 · 2026-07-14", target: "logs/notifications.log", status: "OK", error_message: null, response_payload: { target: "logs/notifications.log" }, attempt_count: 1, created_at: "2026-07-14T08:02:12+08:00" },
  { id: 2, family_id: null, user_id: 1, account_id: null, report_id: null, channel: "wecom", title: "隆基绿能 跌破止损线", target: "wecom-bot", status: "UNKNOWN_CHANNEL", error_message: "channel not registered: wecom", response_payload: {}, attempt_count: 1, created_at: "2026-07-14T09:42:00+08:00" },
  { id: 3, family_id: null, user_id: 1, account_id: null, report_id: null, channel: "email", title: "新闻抓取 429 告警", target: "ops@lingji.cn", status: "DISABLED", error_message: null, response_payload: {}, attempt_count: 1, created_at: "2026-07-14T13:00:00+08:00" },
];

/** ④ /instruments 真形:instrument_type 真枚举 ETF/CONVERTIBLE_BOND、exchange=SH/SZ(旧小写+SSE 为臆造);
 * 全字段含 delist_date/extra/created_at/updated_at。 */
export const instrumentsFixture = [
  { ts_code: "510300.SH", instrument_type: "ETF", name: "沪深300ETF", exchange: "SH", currency: "CNY", list_date: null, delist_date: null, extra: {}, created_at: "2026-07-01T10:00:00+08:00", updated_at: "2026-07-14T09:00:00+08:00" },
  { ts_code: "588000.SH", instrument_type: "ETF", name: "科创50ETF", exchange: "SH", currency: "CNY", list_date: null, delist_date: null, extra: {}, created_at: "2026-07-01T10:00:00+08:00", updated_at: "2026-07-14T09:00:00+08:00" },
  { ts_code: "159915.SZ", instrument_type: "ETF", name: "创业板ETF", exchange: "SZ", currency: "CNY", list_date: null, delist_date: null, extra: {}, created_at: "2026-07-01T10:00:00+08:00", updated_at: "2026-07-14T09:00:00+08:00" },
  { ts_code: "113050.SH", instrument_type: "CONVERTIBLE_BOND", name: "南银转债", exchange: "SH", currency: "CNY", list_date: null, delist_date: null, extra: {}, created_at: "2026-07-02T10:00:00+08:00", updated_at: "2026-07-14T09:00:00+08:00" },
  { ts_code: "127056.SZ", instrument_type: "CONVERTIBLE_BOND", name: "中特转债", exchange: "SZ", currency: "CNY", list_date: null, delist_date: null, extra: {}, created_at: "2026-07-02T10:00:00+08:00", updated_at: "2026-07-14T09:00:00+08:00" },
];

/** ⑤ /admin/audit-logs 真形:补 target_user_id/user_agent/details.session_id(批9 注「无 target_user_id」被本轮 dump 推翻)。 */
export const auditLogsFixture = [
  { id: 1, actor_user_id: 1, target_user_id: 1, action: "login", result: "SUCCESS", ip_address: "10.0.0.12", user_agent: "Mozilla/5.0 (Macintosh) Chrome/126", details: { session_id: 42 }, created_at: "2026-07-14T08:00:00+08:00" },
  { id: 2, actor_user_id: 1, target_user_id: 1, action: "research_run", result: "SUCCESS", ip_address: "10.0.0.12", user_agent: "Mozilla/5.0 (Macintosh) Chrome/126", details: { session_id: 42 }, created_at: "2026-07-14T13:30:00+08:00" },
  { id: 3, actor_user_id: 88, target_user_id: 88, action: "ops_access", result: "DENIED", ip_address: "10.0.0.88", user_agent: "Mozilla/5.0 (iPhone) Safari/17", details: { session_id: 51 }, created_at: "2026-07-14T11:20:00+08:00" },
];

/** ⑤ /llm/calls 真形:分列 prompt/completion/total_tokens(**无聚合 tokens**·旧 fixture 臆造)+ error_class/error_message/metadata;可全 null(失败调用)。 */
export const llmCallsFixture = [
  { id: 1, user_id: 1, provider: "anthropic", profile_id: 3, task_type: "stock_analysis", model: "claude-opus-4-8", status: "success", latency_ms: 12400, prompt_tokens: 14200, completion_tokens: 4040, total_tokens: 18240, error_class: null, error_message: null, metadata: { prompt_hash: "a1b2c3", requested_profile_id: 3 }, created_at: "2026-07-14T13:30:00+08:00" },
  { id: 2, user_id: null, provider: "anthropic", profile_id: null, task_type: "premarket_brief", model: "claude-sonnet-4-6", status: "success", latency_ms: 6800, prompt_tokens: 7100, completion_tokens: 2020, total_tokens: 9120, error_class: null, error_message: null, metadata: { prompt_hash: "d4e5f6", requested_profile_id: null }, created_at: "2026-07-14T08:00:30+08:00" },
  { id: 3, user_id: null, provider: "anthropic", profile_id: null, task_type: "sector_digest", model: "claude-sonnet-4-6", status: "failed", latency_ms: null, prompt_tokens: null, completion_tokens: null, total_tokens: null, error_class: "TimeoutError", error_message: "LLM call timeout after 60s", metadata: { prompt_hash: "9f8e7d", requested_profile_id: null }, created_at: "2026-07-14T08:01:00+08:00" },
];

/** 批9 Codex 核 /instruments/types 真形 data=["string"]:类型列表(与 ④ 真枚举一致)。 */
export const instrumentTypesFixture = ["ETF", "CONVERTIBLE_BOND"];

/** K-17 profile 当前传输行镜像 SELECT * 的已知内部字段；前端边界剥离，fixture 永不放原始 API key。 */
export const llmProviderRegistryFixture = {
  OPENAI: { label: "OpenAI", base_url: "https://api.openai.com/v1", models: ["gpt-5.4-mini", "gpt-5.4"], default_model: "gpt-5.4-mini" },
  DEEPSEEK: { label: "DeepSeek", base_url: "https://api.deepseek.com/v1", models: ["deepseek-chat", "deepseek-reasoner"], default_model: "deepseek-chat" },
};
export const llmProfilesFixture: unknown[] = [];
export const llmProfileConfiguredFixture = {
  id: 7, user_id: 1, name: "主研判模型", provider: "OPENAI", provider_kind: "OFFICIAL",
  base_url: "https://api.openai.com/v1", model: "gpt-5.4-mini", enabled: true, is_default: true,
  timeout_seconds: 60, max_retries: 2, tested_at: "2026-07-19T09:30:00+08:00", test_status: "OK", test_error: null,
  has_api_key: true, api_key_mask: "已配置 · 末四位 7A9C", created_at: "2026-07-19T09:00:00+08:00", updated_at: "2026-07-19T09:30:00+08:00",
  secret_version: 1, metadata: {},
};

/** ⑥ /config/system/tushare 真形:全字段(provider_key/base_url/verify_token_url/mcp_url/tested_at/test_error),test_status 真值 **ENV**(env 注入未测)。 */
export const tushareConfigFixture = {
  provider_key: "tushare",
  provider_type: "market_data",
  display_name: "Tushare Pro",
  source: "env",
  base_url: "https://api.tushare.pro",
  api_url: "https://api.tushare.pro",
  rate_per_minute: 500,
  min_interval_seconds: 0.12,
  parallel_workers: 2,
  verify_token_url: "https://api.tushare.pro",
  mcp_url: "",
  enabled: true,
  has_token: true,
  token_mask: "ts_****9f2a",
  tested_at: null,
  test_status: "ENV",
  test_error: null,
};

/** ⑥ /auth/sessions 真形:{id,created_at,last_seen_at,idle_expires_at,absolute_expires_at,revoked_at,ip_address,user_agent,device_label};
 * 旧 device/last_active_at/current 为臆造字段(后端无「当前会话」信号)。 */
export const authSessionsFixture = [
  { id: 42, created_at: "2026-07-14T08:00:00+08:00", last_seen_at: "2026-07-14T13:42:00+08:00", idle_expires_at: "2026-07-14T15:42:00+08:00", absolute_expires_at: "2026-07-21T08:00:00+08:00", revoked_at: null, revoked_reason: null, ip_address: "10.0.0.12", user_agent: "Mozilla/5.0 (Macintosh) Chrome/126", device_label: null },
  { id: 41, created_at: "2026-07-13T20:10:00+08:00", last_seen_at: "2026-07-13T22:05:00+08:00", idle_expires_at: "2026-07-14T00:05:00+08:00", absolute_expires_at: "2026-07-20T20:10:00+08:00", revoked_at: null, revoked_reason: null, ip_address: "10.0.0.34", user_agent: "Mozilla/5.0 (iPhone) Safari/17", device_label: null },
];

/** POST /notifications/test 回执。 */
export const notificationTestFixture = { results: [{ channel: "local_log", status: "SUCCESS" }] };
