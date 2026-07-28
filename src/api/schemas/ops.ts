import { z } from "zod";

/** 运维域(admin-only):健康/数据源/同步/调度/通知/标的/审计。容错推断,**待合批 CONTRACT-SYNC**(本页不 smoke)。 */
const num = z.coerce.number().finite().nullable().optional();

/** /admin/ops/dashboard:FE-HANDOFF-032 组件块对象(tushare/worker/sync/market/...)→ adapter 取健康灯。 */
export const opsComponentSchema = z
  .object({ status: z.string().nullish(), healthy: z.boolean().nullish(), message: z.string().nullish(), value: num, detail: z.string().nullish() })
  .passthrough();
/** 批9 Codex 核:system_health{status(CRITICAL/WARN)/reasons[]/signals}。 */
export const systemHealthSchema = z
  .object({ status: z.string().nullish(), reasons: z.array(z.string()).default([]), signals: z.record(z.string(), z.unknown()).default({}) })
  .passthrough();
/** 批9 Codex 核:llm_cost.today{cost_est/call_count/budget_exceeded_count}(成本只在 dashboard)。 */
export const llmCostSchema = z
  .object({
    today: z.object({ cost_est: num, call_count: num, budget_exceeded_count: num }).passthrough().nullish(),
    status: z.string().nullish(),
  })
  .passthrough();
export const opsDashboardSchema = z
  .object({
    generated_at: z.string().nullish(),
    window_hours: num,
    // 批9:system_health 是对象(status/reasons/signals),旧 string 兼容。
    system_health: z.union([z.string(), systemHealthSchema]).nullish(),
    tushare: opsComponentSchema.nullish(),
    tasks: opsComponentSchema.nullish(),
    worker: opsComponentSchema.nullish(),
    sync: opsComponentSchema.nullish(),
    market: opsComponentSchema.nullish(),
    data_lag: opsComponentSchema.nullish(),
    data_quality_gate: opsComponentSchema.nullish(),
    scheduler: opsComponentSchema.nullish(),
    // 批9:llm_cost 有 today.cost_est(成本卡),旧 component 兼容。
    llm_cost: z.union([llmCostSchema, opsComponentSchema]).nullish(),
    cache_runtime: opsComponentSchema.nullish(),
  })
  .passthrough();
export type OpsDashboard = z.infer<typeof opsDashboardSchema>;
export type SystemHealth = z.infer<typeof systemHealthSchema>;

/** /admin/data-sources/health:批9 Codex 核 results[]{source_key/label/status/latency_ms/error_message/endpoint/last_success_at};**无 error_rate**。 */
export const dataSourceSchema = z
  .object({
    source_key: z.string().nullish(),
    label: z.string().nullish(),
    name: z.string().nullish(),
    source: z.string().nullish(),
    status: z.string().nullish(),
    latency_ms: num,
    error_message: z.string().nullish(),
    endpoint: z.string().nullish(),
    last_success_at: z.string().nullish(),
    last_ok: z.string().nullish(),
    last_checked_at: z.string().nullish(),
    healthy: z.boolean().nullish(),
  })
  .passthrough();
export const dataSourcesHealthSchema = z
  .object({ results: z.array(dataSourceSchema).default([]), summary: z.unknown().nullish(), last_checked_at: z.string().nullish() })
  .passthrough();
export type DataSource = z.infer<typeof dataSourceSchema>;
export type DataSourcesHealth = z.infer<typeof dataSourcesHealthSchema>;

/** /admin/data-sync/*:同步任务(名称/状态/最近运行/行数/错误)。 */
export const dataSyncJobSchema = z
  .object({ name: z.string().nullish(), status: z.string().nullish(), last_run: z.string().nullish(), rows: num, error: z.string().nullish() })
  .passthrough();
export type DataSyncJob = z.infer<typeof dataSyncJobSchema>;

/** /scheduler/status `{running, jobs, advisory_lock}` + /scheduler/runs `job_name/finished_at/latency_ms/attempt_count`。 */
export const schedulerRunSchema = z
  .object({
    id: z.union([z.number(), z.string()]).nullish(),
    job_name: z.string().nullish(),
    job: z.string().nullish(),
    status: z.string().nullish(),
    started_at: z.string().nullish(),
    finished_at: z.string().nullish(),
    latency_ms: num,
    duration_ms: num,
    attempt_count: num,
    result_payload: z.unknown().nullish(),
  })
  .passthrough();
/** 批9 Codex 核:jobs[]{name/description/cron_hour/cron_minute/cron_weekdays/schedule_summary/enabled/last_run_at/next_run_at}。
 * FE-BUG-CRON:真后端 `cron_weekdays: list[int] | None`(response_models SchedulerJob),旧 z.string() 对数组炸整包
 * → status 恒回退 `{jobs:[]}`、UI 假显「0 项·0 启用」(同 QA-N2 装饰字段放倒承重数据)。union 容旧串。 */
export const schedulerJobSchema = z
  .object({
    name: z.string().nullish(),
    description: z.string().nullish(),
    cron_hour: z.union([z.string(), z.number()]).nullish(),
    cron_minute: z.union([z.string(), z.number()]).nullish(),
    cron_weekdays: z.union([z.array(z.number()), z.string()]).nullish(),
    schedule_summary: z.string().nullish(),
    cron: z.string().nullish(),
    enabled: z.boolean().nullish(),
    last_run_at: z.string().nullish(),
    next_run_at: z.string().nullish(),
  })
  .passthrough();
export const schedulerStatusSchema = z
  .object({ running: z.boolean().nullish(), status: z.string().nullish(), jobs: z.array(schedulerJobSchema).default([]), advisory_lock: z.unknown().nullish(), next_run: z.string().nullish() })
  .passthrough();
export type SchedulerRun = z.infer<typeof schedulerRunSchema>;
export type SchedulerJob = z.infer<typeof schedulerJobSchema>;
export type SchedulerStatus = z.infer<typeof schedulerStatusSchema>;

/* ── 批 B:通知/标的/审计 ── */

/** /notifications/channels:通知渠道(渠道/启用/目标/状态)。 */
export const notificationChannelSchema = z
  .object({ id: z.union([z.number(), z.string()]).nullish(), channel: z.string().nullish(), enabled: z.boolean().nullish(), target: z.string().nullish(), status: z.string().nullish() })
  .passthrough();
export type NotificationChannel = z.infer<typeof notificationChannelSchema>;

/** /notifications/logs:发送记录(FE-HANDOFF-032:channel/title/target/status/error_message/attempt_count/created_at)。 */
export const notificationLogSchema = z
  .object({
    id: z.union([z.number(), z.string()]).nullish(),
    created_at: z.string().nullish(),
    sent_at: z.string().nullish(),
    channel: z.string().nullish(),
    title: z.string().nullish(),
    target: z.string().nullish(),
    status: z.string().nullish(),
    error_message: z.string().nullish(),
    attempt_count: num,
  })
  .passthrough();
export type NotificationLog = z.infer<typeof notificationLogSchema>;

/** /instruments:FE-HANDOFF-032(ts_code/instrument_type/name/exchange/currency/list_date)。 */
export const instrumentSchema = z
  .object({
    ts_code: z.string().nullish(),
    instrument_type: z.string().nullish(),
    name: z.string().nullish(),
    exchange: z.string().nullish(),
    currency: z.string().nullish(),
    list_date: z.string().nullish(),
    industry: z.string().nullish(),
    status: z.string().nullish(),
  })
  .passthrough();
export type Instrument = z.infer<typeof instrumentSchema>;

/** /admin/audit-logs:FE-HANDOFF-032(actor_user_id/target_user_id/action/result/ip_address/details/created_at)。 */
export const auditLogSchema = z
  .object({
    id: z.union([z.number(), z.string()]).nullish(),
    created_at: z.string().nullish(),
    actor_user_id: z.union([z.number(), z.string()]).nullish(),
    target_user_id: z.union([z.number(), z.string()]).nullish(),
    action: z.string().nullish(),
    result: z.string().nullish(),
    ip_address: z.string().nullish(),
    details: z.unknown().nullish(),
  })
  .passthrough();
export type AuditLog = z.infer<typeof auditLogSchema>;

/* ── 批 9:LLM 调用审计 / 数据同步策略 / 设置(config) ── */

/** MSW-MIRROR ⑤真 shape:/llm/calls 分列 prompt/completion/total_tokens(**无聚合 tokens 字段**,旧 fixture 臆造)+ 错误面;无成本(成本在 dashboard.llm_cost)。 */
export const llmCallSchema = z
  .object({
    id: z.union([z.number(), z.string()]).nullish(),
    created_at: z.string().nullish(),
    user_id: z.union([z.number(), z.string()]).nullish(),
    provider: z.string().nullish(),
    profile_id: z.union([z.number(), z.string()]).nullish(),
    task_type: z.string().nullish(),
    model: z.string().nullish(),
    prompt_tokens: num,
    completion_tokens: num,
    total_tokens: num,
    latency_ms: num,
    status: z.string().nullish(),
    error_class: z.string().nullish(),
    error_message: z.string().nullish(),
    metadata: z.record(z.string(), z.unknown()).nullish(),
  })
  .passthrough();
export type LlmCall = z.infer<typeof llmCallSchema>;

/** 批9 Codex 核 /admin/data-sync/strategy:policies[]{key/label/table/freshness_sla/status}。 */
export const dataSyncPolicySchema = z
  .object({ key: z.string().nullish(), label: z.string().nullish(), table: z.string().nullish(), freshness_sla: z.string().nullish(), status: z.string().nullish() })
  .passthrough();
/** coverage-snapshot:strategy.audit 与独立 GET 同源;只声明消费字段,其余审计明细透传。 */
export const coverageSnapshotSchema = z
  .object({
    generated_at: z.string().nullish(),
    source_latest_date: z.string().nullish(),
    status: z.string().nullish(),
    grade: z.string().nullish(),
    datasets: z.array(z.record(z.string(), z.unknown())).default([]),
    status_counts: z.record(z.string(), z.unknown()).default({}),
    action_counts: z.record(z.string(), z.unknown()).default({}),
    coverage_issues: z.array(z.record(z.string(), z.unknown())).default([]),
  })
  .passthrough();
/** FE-HANDOFF-054:GET 有快照仍直返旧形;未物化时返 {snapshot:null,refresh_hint}。 */
export const coverageSnapshotResponseSchema = z.union([
  z
    .object({
      // 只能以 null 判空:旧直返快照本身也有 snapshot 元数据对象,不能仅按 key 存在分流。
      snapshot: z.null(),
      refresh_hint: z.string().nullish().catch(null),
    })
    .passthrough(),
  coverageSnapshotSchema.transform((snapshot) => ({ snapshot, refresh_hint: null })),
]);
/** OPS-PERF/FE-050:strategy.audit 破坏性改为 coverage snapshot;装饰字段漂移不拖垮 policies。 */
export const dataSyncStrategySchema = z
  .object({
    policies: z.array(dataSyncPolicySchema).default([]),
    audit: coverageSnapshotSchema.nullish().catch(null),
    audit_available: z.boolean().nullish().catch(null),
    audit_source: z.literal("coverage_snapshot").nullish().catch(null),
    audit_generated_at: z.string().nullish().catch(null),
    refresh_hint: z.string().nullish().catch(null),
  })
  .passthrough();
const taskIdSchema = z.union([z.number(), z.string()]);
export const coverageRefreshDispatchSchema = z
  .object({ task: z.object({ id: taskIdSchema.nullish() }).passthrough(), dispatch: z.unknown().nullish() })
  .passthrough();
export const coverageRefreshTaskSchema = z
  .object({ id: taskIdSchema.nullish(), status: z.string().nullish(), error_summary: z.string().nullish(), result: z.record(z.string(), z.unknown()).nullish() })
  .passthrough();
export type DataSyncPolicy = z.infer<typeof dataSyncPolicySchema>;
export type CoverageSnapshot = z.infer<typeof coverageSnapshotSchema>;

/** CONTRACT-FINAL K-17:个人 provider registry/profile 全行严格消费，密钥仅允许 mask。 */
export const llmProviderSchema = z.object({
  label: z.string(), base_url: z.string(), models: z.array(z.string()), default_model: z.string(),
}).strict();
export const llmProviderRegistrySchema = z.record(z.string(), llmProviderSchema);
const llmProfilePublicFields = {
  id: z.number().int(), user_id: z.number().int(), name: z.string(), provider: z.string(),
  provider_kind: z.enum(["OFFICIAL", "CUSTOM"]), base_url: z.string(), model: z.string(),
  enabled: z.boolean(), is_default: z.boolean(), timeout_seconds: z.number().int(), max_retries: z.number().int(),
  tested_at: z.string().nullable(), test_status: z.string().nullable(), test_error: z.string().nullable(),
  has_api_key: z.boolean(), api_key_mask: z.string().nullable(), created_at: z.string(), updated_at: z.string(),
};
/** 当前 SELECT * 过渡行会带两个内部字段；边界接收后立即剥离，cache/UI 只见 K-17 公共字段。 */
export const llmProfileTransportSchema = z.object({
  ...llmProfilePublicFields,
  secret_version: z.number().int().nonnegative().optional(),
  metadata: z.record(z.string(), z.unknown()).optional(),
}).strict().transform(({ secret_version: _secretVersion, metadata: _metadata, ...profile }) => profile);
export const llmProfileSchema = llmProfileTransportSchema;
export const llmProfilesSchema = z.array(llmProfileSchema);
const llmWriteFields = {
  name: z.string().trim().min(1).max(160), provider: z.string().trim().min(1).max(80),
  provider_kind: z.enum(["OFFICIAL", "CUSTOM"]), base_url: z.string().trim().url().max(500).nullable().optional(),
  model: z.string().trim().min(1).max(160), enabled: z.boolean(), is_default: z.boolean(),
  timeout_seconds: z.number().int().min(5).max(300), max_retries: z.number().int().min(0).max(5), confirm: z.literal(true),
};
export const llmProfileCreateSchema = z.object({ ...llmWriteFields, api_key: z.string().trim().min(1).max(1000) }).strict();
export const llmProfileUpdateSchema = z.object({ ...llmWriteFields, api_key: z.string().trim().min(1).max(1000).optional() }).strict();
export const llmProfileTestResultSchema = z.object({
  ok: z.boolean(), error: z.string().nullable().optional(), latency_ms: z.number().nullable().optional(),
  provider: z.string().optional(), model: z.string().optional(), profile: llmProfileSchema.nullable().optional(),
}).strict();
export const llmProfileDeleteSchema = z.object({ ok: z.boolean() }).strict();
export type LlmProviderRegistry = z.infer<typeof llmProviderRegistrySchema>;
export type LlmProfile = z.infer<typeof llmProfileSchema>;
export type LlmProfileCreateInput = z.infer<typeof llmProfileCreateSchema>;
export type LlmProfileUpdateInput = z.infer<typeof llmProfileUpdateSchema>;

/** 批9 Codex 核 /config/system/tushare:{display_name/rate_per_minute/enabled/has_token/token_mask/test_status}。 */
export const tushareConfigSchema = z
  .object({
    display_name: z.string().nullish(),
    rate_per_minute: num,
    enabled: z.boolean().nullish(),
    has_token: z.boolean().nullish(),
    token_mask: z.string().nullish(),
    test_status: z.string().nullish(),
  })
  .passthrough();
export type TushareConfig = z.infer<typeof tushareConfigSchema>;

/** /auth/sessions 当前认证用户会话，严格保留真实字段。 */
export const authSessionSchema = z.object({
  id: z.number().int(), created_at: z.string(), last_seen_at: z.string(), idle_expires_at: z.string(),
  absolute_expires_at: z.string(), revoked_at: z.string().nullable(), revoked_reason: z.string().nullable(),
  ip_address: z.string().nullable(), user_agent: z.string().nullable(), device_label: z.string().nullable(),
}).strict();
export const authSessionsSchema = z.array(authSessionSchema);
export type AuthSession = z.infer<typeof authSessionSchema>;
