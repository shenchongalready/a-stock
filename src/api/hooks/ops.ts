import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { toast } from "sonner";
import { api, unwrapList, ApiError } from "../client";
import { parseOr } from "../schemas/common";
import {
  opsDashboardSchema,
  dataSourcesHealthSchema,
  schedulerRunSchema,
  schedulerStatusSchema,
  notificationChannelSchema,
  notificationLogSchema,
  instrumentSchema,
  auditLogSchema,
  llmCallSchema,
  tushareConfigSchema,
} from "../schemas/ops";
import { STALE } from "./staleTimes";

export { useRefreshCoverageSnapshot, useTriggerSync } from "./opsAsync";

const DASH_FALLBACK = { services: [], metrics: [] };
const SCHED_FALLBACK = { jobs: [] };

/** GET /admin/ops/dashboard(健康总览;admin-only,enabled 由调用方角色门控)。 */
export function useOpsDashboard(enabled = true) {
  return useQuery({
    queryKey: ["ops", "dashboard"],
    enabled,
    queryFn: ({ signal }) => api.get<unknown>("/admin/ops/dashboard", undefined, { signal }).then((d) => parseOr(opsDashboardSchema, d, DASH_FALLBACK)),
    staleTime: STALE.intraday,
  });
}

const DS_FALLBACK = { results: [] };

/** GET /admin/data-sources/health(FE-HANDOFF-032:`{results, summary, last_checked_at}`)。 */
export function useDataSourcesHealth(enabled = true) {
  return useQuery({
    queryKey: ["ops", "data-sources"],
    enabled,
    queryFn: ({ signal }) => api.get<unknown>("/admin/data-sources/health", undefined, { signal }).then((d) => parseOr(dataSourcesHealthSchema, d, DS_FALLBACK)),
    staleTime: STALE.intraday,
  });
}

/** R1-03:404-only 降级(端点缺失=拆分本意,诚实 null);500/403/超时等 rethrow → query 进错误态,不再吞成假空态。
 * 回炉简化:原 403 文案特判已删——非 admin 被 OpsPage 页面级 guard 先拦(不挂载视图),分支不可达。 */
export function nullIf404(error: unknown): null {
  if (error instanceof ApiError && error.status === 404) return null;
  throw error;
}

/**
 * GET /admin/data-sync/{strategy,coverage-snapshot}(FE-HANDOFF-033)。
 * 两端点必须保持独立 query:coverage 空快照可能慢或超时,不能拖垮 strategy/audit 刷新入口。
 * 死 plan fetch 已全清:backfill-plan(URLBUG-R3·043 裁 c)、catch-up-plan(本微车·同 F7 零消费)。
 */
export function useDataSync(enabled = true) {
  const strategy = useQuery({
    queryKey: ["ops", "data-sync", "strategy"],
    enabled,
    queryFn: ({ signal }) => api.get<unknown>("/admin/data-sync/strategy", undefined, { signal }).catch(nullIf404),
    staleTime: STALE.intraday,
  });
  const coverageSnapshot = useQuery({
    queryKey: ["ops", "data-sync", "coverage-snapshot"],
    enabled,
    queryFn: ({ signal }) => api.get<unknown>("/admin/data-sync/coverage-snapshot", undefined, { signal }).catch(nullIf404),
    staleTime: STALE.intraday,
  });
  return { strategy, coverageSnapshot };
}

/** GET /scheduler/status(调度状态)。 */
export function useSchedulerStatus(enabled = true) {
  return useQuery({
    queryKey: ["ops", "scheduler", "status"],
    enabled,
    queryFn: ({ signal }) => api.get<unknown>("/scheduler/status", undefined, { signal }).then((d) => parseOr(schedulerStatusSchema, d, SCHED_FALLBACK)),
    staleTime: STALE.intraday,
  });
}

/** GET /scheduler/runs(调度运行记录)。 */
export function useSchedulerRuns(enabled = true) {
  return useQuery({
    queryKey: ["ops", "scheduler", "runs"],
    enabled,
    queryFn: ({ signal }) => api.get<unknown>("/scheduler/runs", undefined, { signal }).then((d) => unwrapList(d, schedulerRunSchema)),
    staleTime: STALE.intraday,
  });
}

/** GET /notifications/channels(通知渠道)。 */
export function useNotificationChannels(enabled = true) {
  return useQuery({
    queryKey: ["ops", "notifications", "channels"],
    enabled,
    queryFn: ({ signal }) => api.get<unknown>("/notifications/channels", undefined, { signal }).then((d) => unwrapList(d, notificationChannelSchema)),
    staleTime: STALE.analysis,
  });
}

/** GET /notifications/logs(发送记录;FE-HANDOFF-032)。 */
export function useNotificationHistory(enabled = true) {
  return useQuery({
    queryKey: ["ops", "notifications", "logs"],
    enabled,
    queryFn: ({ signal }) => api.get<unknown>("/notifications/logs", undefined, { signal }).then((d) => unwrapList(d, notificationLogSchema)),
    staleTime: STALE.analysis,
  });
}

/** GET /instruments(标的主数据,密集表)。 */
export function useInstruments(params?: Record<string, unknown>, enabled = true) {
  return useQuery({
    queryKey: ["ops", "instruments", params ?? null],
    enabled,
    queryFn: ({ signal }) => api.get<unknown>("/instruments", params, { signal }).then((d) => unwrapList(d, instrumentSchema)),
    staleTime: STALE.reference,
  });
}

/** GET /admin/audit-logs(审计日志)。 */
export function useAuditLogs(params?: Record<string, unknown>, enabled = true) {
  return useQuery({
    queryKey: ["ops", "audit-logs", params ?? null],
    enabled,
    queryFn: ({ signal }) => api.get<unknown>("/admin/audit-logs", params, { signal }).then((d) => unwrapList(d, auditLogSchema)),
    staleTime: STALE.analysis,
  });
}

/** GET /instruments/types(批9:string[])。 */
export function useInstrumentTypes(enabled = true) {
  return useQuery({
    queryKey: ["ops", "instrument-types"],
    enabled,
    queryFn: async ({ signal }) => {
      const d = await api.get<unknown>("/instruments/types", undefined, { signal });
      const arr = Array.isArray(d) ? d : Array.isArray((d as { types?: unknown })?.types) ? (d as { types: unknown[] }).types : [];
      return arr.filter((x): x is string => typeof x === "string");
    },
    staleTime: STALE.reference,
  });
}

/** GET /llm/calls(批9:LLM 调用审计 tokens/latency,无成本)。 */
export function useLlmCalls(params?: Record<string, unknown>, enabled = true) {
  return useQuery({
    queryKey: ["ops", "llm-calls", params ?? null],
    enabled,
    queryFn: ({ signal }) => api.get<unknown>("/llm/calls", params, { signal }).then((d) => unwrapList(d, llmCallSchema)),
    staleTime: STALE.analysis,
  });
}

const TUSHARE_FALLBACK = { enabled: false, has_token: false };

/** GET /config/system/tushare(批9:token_mask/rate_per_minute/test_status)。 */
export function useTushareConfig(enabled = true) {
  return useQuery({
    queryKey: ["ops", "tushare-config"],
    enabled,
    queryFn: ({ signal }) => api.get<unknown>("/config/system/tushare", undefined, { signal }).then((d) => parseOr(tushareConfigSchema, d, TUSHARE_FALLBACK)),
    staleTime: STALE.reference,
  });
}

/* ── 写动作(admin;调用方一律二次确认后再 mutate) ── */

/** PUT /scheduler/jobs/{name}/toggle(启停调度作业;FE-HANDOFF-041 ③:后端路由带 /toggle,裸 {name} 打必 404/405)。 */
export function useToggleSchedulerJob() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: ({ name, enabled }: { name: string; enabled: boolean }) => api.put<unknown>(`/scheduler/jobs/${encodeURIComponent(name)}/toggle`, { enabled }),
    onSuccess: () => {
      toast.success("已更新调度作业");
      qc.invalidateQueries({ queryKey: ["ops", "scheduler", "status"] });
    },
    onError: () => toast.error("更新调度作业失败"),
  });
}

/** POST /notifications/test(测试推送)。 */
export function useTestNotification() {
  return useMutation({
    mutationFn: (channel?: string) => api.post<unknown>("/notifications/test", channel ? { channel } : {}),
    onSuccess: () => toast.success("测试推送已发送"),
    onError: () => toast.error("测试推送失败"),
  });
}
