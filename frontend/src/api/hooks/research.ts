import { useCallback, useEffect, useRef } from "react";
import { useMutation, useQuery, useQueryClient, type Query } from "@tanstack/react-query";
import { toast } from "sonner";
import { api, LONG_TIMEOUT_MS, unwrapList } from "../client";
import { parseStrict, parseOr } from "../schemas/common";
import {
  factorConclusionsSchema,
  eventConclusionsSchema,
  recommendationRowSchema,
  recommendationStatsSchema,
  recommendationEvaluateSchema,
  researchTaskSchema,
  marketRegimeSchema,
  researchSignalsSchema,
} from "../schemas/research";
import { STALE } from "./staleTimes";
import { useAsyncTaskMutation } from "./asyncTaskMutation";
import { invalidateWatchlistLifecycleTruth } from "../queryInvalidationPolicies";

const REGIME_FALLBACK = { signals: {}, style_tilts: [], factor_direction: [] };

/** GET /research/stocks/{code}/signals(机构研报评级;补接单 B6,个股新闻研报右栏用)。 */
export function useResearchSignals(code?: string) {
  return useQuery({
    queryKey: ["research", "signals", code],
    enabled: !!code,
    queryFn: ({ signal }) => api.get<unknown>(`/research/stocks/${code}/signals`, undefined, { signal }).then((d) => parseOr(researchSignalsSchema, d, { items: [] })),
    staleTime: STALE.analysis,
  });
}

/** GET /analytics/market/regime(市场状态 regime;归研究中心)。 */
export function useMarketRegime(params?: Record<string, unknown>) {
  return useQuery({
    queryKey: ["market", "regime", params ?? null],
    queryFn: ({ signal }) => api.get<unknown>("/analytics/market/regime", params, { signal }).then((d) => parseOr(marketRegimeSchema, d, REGIME_FALLBACK)),
    staleTime: STALE.analysis,
  });
}

/** GET /tasks(研究运行任务;轮询进行中任务)。 */
export function useResearchTasks(params?: Record<string, unknown>) {
  return useQuery({
    queryKey: ["tasks", params ?? null],
    queryFn: ({ signal }) => api.get<unknown>("/tasks", params, { signal }).then((d) => unwrapList(d, researchTaskSchema)),
    staleTime: STALE.intraday,
  });
}

/**
 * 发起研究运行(FE-HANDOFF-033:POST /tasks 404 → 真实端点)。
 * 个股研判/快速调研走 `POST /stocks/{code}/analyze/async`(已确认);无 ts_code 的类型暂不支持(端点待后端确认)。
 */
export function useStartResearchTask() {
  const qc = useQueryClient();
  const dispatchedCodeRef = useRef<string | undefined>(undefined);
  const invalidateLifecycle = useCallback(() => {
    void qc.invalidateQueries({ queryKey: ["tasks"] });
    void invalidateWatchlistLifecycleTruth(qc);
  }, [qc]);
  const flow = useAsyncTaskMutation<{ task_type: string; ts_code?: string }>({
    scope: "research-stock-analysis",
    dispatch: (body) => {
      if (!body.ts_code) return Promise.reject(new Error("该研究类型发起端点待后端确认"));
      dispatchedCodeRef.current = body.ts_code;
      return api.post<unknown>(`/stocks/${body.ts_code}/analyze/async`, { ts_code: body.ts_code }, undefined, { timeoutMs: LONG_TIMEOUT_MS });
    },
    acceptedMessage: "已发起研判,任务排队中",
    errorMessage: "发起失败",
    onAccepted: invalidateLifecycle,
  });
  useEffect(() => {
    if (!flow.done) return;
    invalidateLifecycle();
    const code = dispatchedCodeRef.current;
    if (code) void qc.invalidateQueries({ queryKey: ["reports", "stock", code] });
  }, [flow.done, invalidateLifecycle, qc]);
  return flow;
}

function isReportsListQuery(query: Query): boolean {
  const [root, params] = query.queryKey;
  return query.queryKey.length === 2 && root === "reports" && (params === null || (params !== null && typeof params === "object" && !Array.isArray(params)));
}

function useReportTask(kind: "premarket" | "event", scope: string, endpoint: string, acceptedMessage: string) {
  const qc = useQueryClient();
  const flow = useAsyncTaskMutation<void>({
    scope,
    dispatch: () => api.post<unknown>(endpoint, {}, undefined, { timeoutMs: LONG_TIMEOUT_MS }),
    acceptedMessage,
    errorMessage: "发起失败",
    onAccepted: () => void qc.invalidateQueries({ queryKey: ["tasks"] }),
  });
  useEffect(() => {
    if (!flow.done) return;
    void qc.invalidateQueries({ queryKey: ["tasks"] });
    void qc.invalidateQueries({ predicate: isReportsListQuery });
    if (kind === "premarket") void qc.invalidateQueries({ queryKey: ["report", "premarket", "latest"], exact: true });
  }, [flow.done, kind, qc]);
  return flow;
}

/** POST /reports/premarket/generate/async → 公共 task 轮询。 */
export function useStartPremarketBrief() {
  return useReportTask("premarket", "research-premarket-brief", "/reports/premarket/generate/async", "盘前简报任务已发起");
}

/** POST /workflows/event-driven-report/async → 公共 task 轮询。 */
export function useStartEventReport() {
  return useReportTask("event", "research-event-report", "/workflows/event-driven-report/async", "事件研报任务已发起");
}

/** GET /analytics/research/factor-conclusions。 */
export function useFactorConclusions(params?: Record<string, unknown>) {
  return useQuery({
    queryKey: ["research", "factor-conclusions", params ?? null],
    queryFn: ({ signal }) =>
      api.get<unknown>("/analytics/research/factor-conclusions", params, { signal }).then((d) => parseStrict(factorConclusionsSchema, d)),
    staleTime: STALE.analysis,
  });
}

/** GET /analytics/research/event-conclusions。 */
export function useEventConclusions(params?: Record<string, unknown>) {
  return useQuery({
    queryKey: ["research", "event-conclusions", params ?? null],
    queryFn: ({ signal }) =>
      api.get<unknown>("/analytics/research/event-conclusions", params, { signal }).then((d) => parseStrict(eventConclusionsSchema, d)),
    staleTime: STALE.analysis,
  });
}

/** GET /recommendations(list)。 */
export function useRecommendations(params?: Record<string, unknown>) {
  return useQuery({
    queryKey: ["recommendations", params ?? null],
    queryFn: ({ signal }) => api.get<unknown>("/recommendations", params, { signal }).then((d) => unwrapList(d, recommendationRowSchema)),
    staleTime: STALE.analysis,
  });
}

/** GET /recommendations/stats。 */
export function useRecommendationStats() {
  return useQuery({
    queryKey: ["recommendations", "stats"],
    queryFn: ({ signal }) => api.get<unknown>("/recommendations/stats", undefined, { signal }).then((d) => parseStrict(recommendationStatsSchema, d)),
    staleTime: STALE.analysis,
  });
}

export function isAdminRole(role?: string | null): boolean {
  return (role ?? "").trim().toLowerCase() === "admin";
}

/** POST /recommendations/evaluate → invalidate recommendations + stats(SPECS ③ 失效图)。 */
export function useEvaluateRecommendations(role?: string | null) {
  const qc = useQueryClient();
  const canEvaluate = isAdminRole(role);
  return useMutation({
    mutationFn: (body?: unknown) =>
      canEvaluate
        ? api.post<unknown>("/recommendations/evaluate", body).then((d) => parseStrict(recommendationEvaluateSchema, d))
        : Promise.reject(new Error("仅管理员可执行评估回填")),
    retry: false,
    onSuccess: (res) => {
      qc.invalidateQueries({ queryKey: ["recommendations"] });
      toast.success(`已评估 ${res.evaluated_count} 条建议`);
    },
    onError: (error) => toast.error(error instanceof Error && error.message === "仅管理员可执行评估回填" ? error.message : "评估失败"),
  });
}
