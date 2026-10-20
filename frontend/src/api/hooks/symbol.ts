import { useCallback, useEffect, useRef } from "react";
import { useMutation, useQuery } from "@tanstack/react-query";
import { toast } from "sonner";
import { api, unwrapList } from "../client";
import { parseOr, parseStrict } from "../schemas/common";
import { stockChainMappingsSchema } from "../schemas/mapping";
import {
  intradayResponseSchema,
  dailyQuoteRowSchema,
  riskScoreSchema,
  valuationVerdictSchema,
  valuationPercentileSchema,
  stockInfoSchema,
  factorSnapshotSchema,
  fundFlowSchema,
  dragonTigerRowSchema,
  eventImpactSchema,
  announcementInsightSchema,
  industryComparisonSchema,
  llmChatResponseSchema,
  type LlmChatResponse,
} from "../schemas/symbol";
import { STALE } from "./staleTimes";
import { useReportsWithFirstDetail } from "./reports";
import { isAbortError } from "@/lib/publicError";

export { useAnalyzeStock } from "./symbolAnalysis";

const enabled = (code?: string) => ({ enabled: !!code });

export function useIntraday(code?: string) {
  return useQuery({
    queryKey: ["quote", "intraday", code],
    ...enabled(code),
    queryFn: ({ signal }) =>
      api
        .get<unknown>(`/quote/intraday/${code}`, undefined, { signal })
        .then((d) => parseOr(intradayResponseSchema, d, { today_points: [], previous_points: [] })),
    staleTime: STALE.intraday,
  });
}

export function useDailyQuotes(code?: string, params?: Record<string, unknown>) {
  return useQuery({
    queryKey: ["stock", code, "daily-quotes", params ?? null],
    ...enabled(code),
    queryFn: ({ signal }) => api.get<unknown>(`/stocks/${code}/daily-quotes`, params, { signal }).then((d) => unwrapList(d, dailyQuoteRowSchema)),
    staleTime: STALE.daily,
  });
}

export function useRiskScore(code?: string) {
  return useQuery({
    queryKey: ["analytics", "risk-score", code],
    ...enabled(code),
    queryFn: ({ signal }) =>
      api
        .get<unknown>(`/analytics/stocks/${code}/risk-score`, undefined, { signal })
        .then((d) => parseOr(riskScoreSchema, d, { breakdown: [] })),
    staleTime: STALE.analysis,
  });
}

export function useValuationVerdict(code?: string) {
  return useQuery({
    queryKey: ["analytics", "valuation-verdict", code],
    ...enabled(code),
    queryFn: ({ signal }) =>
      api
        .get<unknown>(`/analytics/stocks/${code}/valuation-verdict`, undefined, { signal })
        .then((d) => parseOr(valuationVerdictSchema, d, { reason: [] })),
    staleTime: STALE.analysis,
  });
}

/** GET /analytics/stocks/{code}/valuation-percentile(近3年估值分位;复审新接)。 */
export function useValuationPercentile(code?: string) {
  return useQuery({
    queryKey: ["analytics", "valuation-percentile", code],
    ...enabled(code),
    queryFn: ({ signal }) =>
      api
        .get<unknown>(`/analytics/stocks/${code}/valuation-percentile`, undefined, { signal })
        .then((d) => parseStrict(valuationPercentileSchema, d)),
    staleTime: STALE.analysis,
  });
}

/** GET /stocks/{code}(个股基本信息;复审:industry 来源)。 */
export function useStockInfo(code?: string) {
  return useQuery({
    queryKey: ["stock", "info", code],
    ...enabled(code),
    queryFn: ({ signal }) => api.get<unknown>(`/stocks/${code}`, undefined, { signal }).then((d) => parseOr(stockInfoSchema, d, {})),
    staleTime: STALE.daily,
  });
}

export function useFactorSnapshot(code?: string) {
  return useQuery({
    queryKey: ["analytics", "factors", code],
    ...enabled(code),
    queryFn: ({ signal }) => api.get<unknown>(`/analytics/stocks/${code}/factors`, undefined, { signal }).then((d) => parseOr(factorSnapshotSchema, d, { factors: [] })),
    staleTime: STALE.analysis,
  });
}

export function useFundFlow(code?: string) {
  return useQuery({
    queryKey: ["quote", "fund-flow", code],
    ...enabled(code),
    queryFn: ({ signal }) => api.get<unknown>(`/quote/fund-flow/${code}`, undefined, { signal }).then((d) => parseOr(fundFlowSchema, d, { points: [] })),
    staleTime: STALE.intraday,
  });
}

export function useDragonTiger(params?: Record<string, unknown>) {
  return useQuery({
    queryKey: ["market", "dragon-tiger", params ?? null],
    queryFn: ({ signal }) => api.get<unknown>("/market/dragon-tiger", params, { signal }).then((d) => unwrapList(d, dragonTigerRowSchema)),
    staleTime: STALE.daily,
  });
}

/** 该股最新 stock_analysis 研报(列表 filter,取首条)。详情用 hooks/reports 的 useReportDetail。 */
export function useStockReports(code?: string) {
  // FE-HANDOFF-030:filter 用 ts_code；查询键沿用既有 stock reports 键，K-14 仅 opt-in 合包首条详情。
  return useReportsWithFirstDetail(
    { ts_code: code, report_type: "stock_analysis", limit: 1 },
    { queryKey: ["reports", "stock", code], enabled: !!code },
  );
}

/** GET /events/by-stock/{code}(个股事件影响)。 */
export function useEventsByStock(code?: string) {
  return useQuery({
    queryKey: ["events", "by-stock", code],
    ...enabled(code),
    queryFn: ({ signal }) => api.get<unknown>(`/events/by-stock/${code}`, undefined, { signal }).then((d) => unwrapList(d, eventImpactSchema)),
    staleTime: STALE.analysis,
  });
}

/** GET /analytics/stocks/{code}/announcement-insights(公告洞察;补接单 B5)。 */
export function useAnnouncementInsights(code?: string) {
  return useQuery({
    queryKey: ["analytics", "announcement-insights", code],
    ...enabled(code),
    queryFn: ({ signal }) => api.get<unknown>(`/analytics/stocks/${code}/announcement-insights`, undefined, { signal }).then((d) => unwrapList(d, announcementInsightSchema)),
    staleTime: STALE.analysis,
  });
}

/** GET /analytics/stocks/{code}/industry-comparison(行业对标;补接单 B7,字段待 Codex 补核)。 */
export function useIndustryComparison(code?: string) {
  return useQuery({
    queryKey: ["analytics", "industry-comparison", code],
    ...enabled(code),
    queryFn: ({ signal }) => api.get<unknown>(`/analytics/stocks/${code}/industry-comparison`, undefined, { signal }).then((d) => parseOr(industryComparisonSchema, d, { metrics: [], peers: [] })),
    staleTime: STALE.analysis,
  });
}

type LlmChatBody = { prompt: string; task_type?: string };
type LlmChatRequest = LlmChatBody & {
  originCode: string;
  requestId: string;
  controller: AbortController;
};
let llmChatRequestSequence = 0;
/** POST /llm/chat：请求与发起标的/序号绑定；切股、卸载或新请求会真实取消旧传输。 */
export function useLlmChat(originCode: string) {
  const currentCodeRef = useRef(originCode);
  const activeIdentityRef = useRef<{ originCode: string; requestId: string } | null>(null);
  const controllerRef = useRef<AbortController | null>(null);
  currentCodeRef.current = originCode;

  const mutation = useMutation<LlmChatResponse, unknown, LlmChatRequest>({
    mutationFn: async ({ originCode: requestCode, requestId, controller, prompt, task_type }) => {
      const payload = await api.post<unknown>("/llm/chat", { prompt, task_type }, undefined, { signal: controller.signal });
      const active = activeIdentityRef.current;
      if (controller.signal.aborted || active?.originCode !== requestCode || active.requestId !== requestId || currentCodeRef.current !== requestCode) {
        throw new DOMException("副驾请求已被新标的取代", "AbortError");
      }
      return parseStrict(llmChatResponseSchema, payload);
    },
    onError: (error, request) => {
      const active = activeIdentityRef.current;
      const isCurrent =
        active?.originCode === request.originCode &&
        active.requestId === request.requestId &&
        currentCodeRef.current === request.originCode;
      if (isCurrent && !isAbortError(error)) toast.error("副驾请求失败");
    },
    onSettled: (_data, _error, request) => {
      const active = activeIdentityRef.current;
      if (controllerRef.current === request.controller && active?.originCode === request.originCode && active.requestId === request.requestId) {
        controllerRef.current = null;
      }
    },
  });

  const resetMutation = mutation.reset;
  const reset = useCallback(() => {
    controllerRef.current?.abort();
    controllerRef.current = null;
    activeIdentityRef.current = null;
    resetMutation();
  }, [resetMutation]);
  useEffect(() => {
    const active = activeIdentityRef.current;
    if (active && active.originCode !== originCode) reset();
  }, [originCode, reset]);

  useEffect(() => () => {
    controllerRef.current?.abort();
    controllerRef.current = null;
    activeIdentityRef.current = null;
  }, []);

  const mutationMutate = mutation.mutate;
  const mutate = useCallback((body: LlmChatBody) => {
    controllerRef.current?.abort();
    const requestId = String(++llmChatRequestSequence);
    const controller = new AbortController();
    activeIdentityRef.current = { originCode, requestId };
    controllerRef.current = controller;
    mutationMutate({ ...body, originCode, requestId, controller });
  }, [mutationMutate, originCode]);

  const active = activeIdentityRef.current;
  const ownsCurrentRequest =
    mutation.variables?.originCode === originCode &&
    active?.originCode === originCode &&
    active.requestId === mutation.variables.requestId;

  return {
    ...mutation,
    data: ownsCurrentRequest ? mutation.data : undefined,
    isPending: mutation.isPending && ownsCurrentRequest,
    mutate,
    reset,
  };
}

/** FE-5(K-4):GET /analytics/stocks/{ts_code}/chain-mappings(产业链映射;后端仅返 ACTIVE)。 */
export function useChainMappings(tsCode: string | undefined) {
  return useQuery({
    queryKey: ["symbol", "chain-mappings", tsCode],
    enabled: !!tsCode,
    queryFn: ({ signal }) =>
      api.get<unknown>(`/analytics/stocks/${tsCode}/chain-mappings`, undefined, { signal }).then((d) => parseStrict(stockChainMappingsSchema, d)),
    staleTime: STALE.analysis,
  });
}
