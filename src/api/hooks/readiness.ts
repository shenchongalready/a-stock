import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { toast } from "sonner";
import { api } from "../client";
import { parseStrict } from "../schemas/common";
import { reportReadinessSchema } from "../schemas/reportReadiness";
import { STALE } from "./staleTimes";

export const READINESS_PENDING_POLL_MS = 30_000;
export const READINESS_PENDING_MAX_POLL_MS = 120_000;
export const READINESS_PENDING_MAX_DURATION_MS = 10 * 60_000;
export const READINESS_PENDING_JITTER_RATIO = 0.2;

export type ReadinessPollingOptions = {
  baseMs?: number;
  maxMs?: number;
  maxDurationMs?: number;
  random?: () => number;
};

/** 30s→60s→120s 封顶；random=0/1 对应 -20%/+20%，便于用确定随机源测试。 */
export function readinessPendingPollDelay(
  attempt: number,
  options: Pick<ReadinessPollingOptions, "baseMs" | "maxMs" | "random"> = {},
) {
  const baseMs = options.baseMs ?? READINESS_PENDING_POLL_MS;
  const maxMs = options.maxMs ?? READINESS_PENDING_MAX_POLL_MS;
  const cappedBase = Math.min(maxMs, baseMs * 2 ** Math.max(0, attempt));
  const random = Math.max(0, Math.min(1, (options.random ?? Math.random)()));
  return Math.round(cappedBase * (1 - READINESS_PENDING_JITTER_RATIO + random * READINESS_PENDING_JITTER_RATIO * 2));
}

/** GET /analytics/report-readiness/scan。 */
export function useReportReadinessScan(
  params?: Record<string, unknown>,
  polling: number | ReadinessPollingOptions = {},
) {
  const qc = useQueryClient();
  const baseMs = typeof polling === "number" ? polling : polling.baseMs ?? READINESS_PENDING_POLL_MS;
  const maxMs = typeof polling === "number" ? polling * 4 : polling.maxMs ?? READINESS_PENDING_MAX_POLL_MS;
  const maxDurationMs = typeof polling === "number" ? READINESS_PENDING_MAX_DURATION_MS : polling.maxDurationMs ?? READINESS_PENDING_MAX_DURATION_MS;
  const random = typeof polling === "number" ? Math.random : polling.random ?? Math.random;
  const paramsKey = JSON.stringify(params ?? null);
  const queryKey = useMemo(() => ["report-readiness", "scan", params ?? null] as const, [paramsKey]);
  const [pendingPollingStopped, setPendingPollingStopped] = useState(false);
  const pendingStartedAtRef = useRef<number | null>(null);
  const cycleDataBaselineRef = useRef(0);
  const delayCacheRef = useRef<{ updateCount: number; delay: number } | null>(null);
  const stopTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const clearStopTimer = useCallback(() => {
    if (stopTimerRef.current != null) clearTimeout(stopTimerRef.current);
    stopTimerRef.current = null;
  }, []);
  const armStopTimer = useCallback(() => {
    clearStopTimer();
    pendingStartedAtRef.current = Date.now();
    stopTimerRef.current = setTimeout(() => setPendingPollingStopped(true), maxDurationMs);
  }, [clearStopTimer, maxDurationMs]);

  const query = useQuery({
    queryKey,
    // FE-PERF-LAB-LAZY ②:scan 是**重计算 GET**(~6.5s)——全局 5xx 保留一次 retry 对普通读合理、
    // 对它错配(500 重试=再触发一次全量重计算)→ retry:false;signal 透传(卸载/切页即取消)。
    retry: false,
    queryFn: ({ signal }) =>
      api.get<unknown>("/analytics/report-readiness/scan", params, { signal }).then((d) => parseStrict(reportReadinessSchema, d)),
    // pending=服务端已排队生成快照；指数退避+抖动，ready 或 10 分钟上限即停。
    refetchInterval: (state) => {
      if (pendingPollingStopped || !state.state.data?.items.some((item) => item.status === "pending")) return false;
      const updateCount = state.state.dataUpdateCount;
      if (delayCacheRef.current?.updateCount === updateCount) return delayCacheRef.current.delay;
      const attempt = Math.max(0, updateCount - 1 - cycleDataBaselineRef.current);
      const delay = readinessPendingPollDelay(attempt, { baseMs, maxMs, random });
      delayCacheRef.current = { updateCount, delay };
      return delay;
    },
    refetchIntervalInBackground: false,
    staleTime: STALE.analysis,
  });
  const hasPending = query.data?.items.some((item) => item.status === "pending") ?? false;

  useEffect(() => {
    clearStopTimer();
    pendingStartedAtRef.current = null;
    cycleDataBaselineRef.current = qc.getQueryState(queryKey)?.dataUpdateCount ?? 0;
    delayCacheRef.current = null;
    setPendingPollingStopped(false);
  }, [clearStopTimer, paramsKey, qc, queryKey]);

  useEffect(() => {
    if (!hasPending) {
      clearStopTimer();
      pendingStartedAtRef.current = null;
      cycleDataBaselineRef.current = qc.getQueryState(queryKey)?.dataUpdateCount ?? 0;
      delayCacheRef.current = null;
      setPendingPollingStopped((stopped) => stopped ? false : stopped);
      return;
    }
    if (pendingStartedAtRef.current == null) armStopTimer();
  }, [armStopTimer, clearStopTimer, hasPending, qc, queryKey]);

  useEffect(() => () => clearStopTimer(), [clearStopTimer]);

  const restartPendingPolling = useCallback(() => {
    cycleDataBaselineRef.current = qc.getQueryState(queryKey)?.dataUpdateCount ?? 0;
    delayCacheRef.current = null;
    setPendingPollingStopped(false);
    armStopTimer();
    return query.refetch();
  }, [armStopTimer, qc, query, queryKey]);

  return { ...query, pendingPollingStopped: hasPending && pendingPollingStopped, restartPendingPolling };
}

/** POST /analytics/report-readiness/repair → invalidate scan。 */
export function useRepairReadiness() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (body?: unknown) =>
      api.post<unknown>("/analytics/report-readiness/repair", body).then((d) => parseStrict(reportReadinessSchema, d)),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["report-readiness"] });
      toast.success("已发起修复");
    },
    onError: () => toast.error("修复失败"),
  });
}
