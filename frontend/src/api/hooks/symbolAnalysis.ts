import { useCallback, useEffect, useMemo, useRef } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { api } from "../client";
import { useAsyncTaskMutation } from "./asyncTaskMutation";

export const SYMBOL_TERMINAL_RECOVERY_DELAY_MS = 10 * 60_000 + 30_000;

const RECOVERABLE_TASK_STATUSES = new Set(["failed", "error", "cancelled", "canceled"]);

export function isRecoverableStockAnalysisStatus(status: string | null | undefined): boolean {
  return status != null && RECOVERABLE_TASK_STATUSES.has(status);
}

export function stockAnalysisFailureMessage(
  failed: boolean,
  errorSummary: string | null | undefined,
  taskStatus?: string | null,
): string | null {
  if (!failed) return null;
  const detail = errorSummary?.trim();
  if (detail) return detail;
  if (taskStatus === "cancelled" || taskStatus === "canceled") return "分析任务已取消";
  return "分析未完成，请重试";
}

type RecoveryInput = {
  originCode?: string;
  originScope?: string;
  taskId?: string | number | null;
  taskStatus?: string | null;
};

function recoveryIdentity({ originCode, originScope, taskId, taskStatus }: RecoveryInput): string | null {
  if (!originCode || !originScope || taskId == null || !isRecoverableStockAnalysisStatus(taskStatus)) return null;
  return `${originScope}:${originCode}:${taskId}`;
}

/** K-26:明确失败任务只在当前页面存活时安排一次恢复窗后的事实重取。 */
export function useStockAnalysisTerminalRecovery(input: RecoveryInput): () => void {
  const qc = useQueryClient();
  const identity = recoveryIdentity(input);
  const activeIdentityRef = useRef(identity);
  const timerRef = useRef<{ identity: string; handle: ReturnType<typeof setTimeout> } | null>(null);
  activeIdentityRef.current = identity;

  const cancel = useCallback(() => {
    const timer = timerRef.current;
    if (timer) clearTimeout(timer.handle);
    timerRef.current = null;
    activeIdentityRef.current = null;
  }, []);

  useEffect(() => {
    if (!identity) {
      cancel();
      return;
    }
    if (timerRef.current?.identity === identity) return;
    cancel();
    activeIdentityRef.current = identity;
    const handle = setTimeout(() => {
      if (activeIdentityRef.current !== identity || timerRef.current?.identity !== identity) return;
      timerRef.current = null;
      void qc.invalidateQueries({ queryKey: ["watchlist"], refetchType: "active" });
      void qc.invalidateQueries({ queryKey: ["action-queue"], refetchType: "active" });
    }, SYMBOL_TERMINAL_RECOVERY_DELAY_MS);
    timerRef.current = { identity, handle };
    return () => {
      if (timerRef.current?.identity === identity) cancel();
    };
  }, [cancel, identity, qc]);

  return cancel;
}

/** POST /stocks/{code}/analyze/async → 精确 task 轮询 + 报告/生命周期收口。 */
export function useAnalyzeStock(code?: string) {
  const qc = useQueryClient();
  const invalidatedDoneTaskRef = useRef<string | null>(null);
  const scope = `stock-analysis:${code ?? "missing"}`;
  const invalidateAccepted = useCallback((originCode: string) => {
    void qc.invalidateQueries({ queryKey: ["reports", "stock", originCode], refetchType: "none" });
    void qc.invalidateQueries({ queryKey: ["watchlist"] });
    void qc.invalidateQueries({ queryKey: ["action-queue"] });
  }, [qc]);
  const invalidateDone = useCallback((originCode: string) => {
    void qc.invalidateQueries({ queryKey: ["reports", "stock", originCode] });
    void qc.invalidateQueries({ queryKey: ["watchlist"] });
    void qc.invalidateQueries({ queryKey: ["action-queue"] });
  }, [qc]);
  const flow = useAsyncTaskMutation<{ originCode: string; originScope: string }>({
    scope,
    scopeForVariables: (variables) => variables.originScope,
    dispatch: ({ originCode }) => {
      if (!originCode) return Promise.reject(new Error("缺少股票代码"));
      return api.post<unknown>(`/stocks/${originCode}/analyze/async`, { ts_code: originCode });
    },
    acceptedMessage: "已发起重新分析,任务运行中",
    errorMessage: "发起分析失败",
    // accepted 属于 dispatch 发起时的不可变 origin：即使当前已切到 B，也只标旧 A 报告 stale，
    // 并刷新全局生命周期真值；绝不把 B 报告键当成 A 的完成面。
    onAccepted: ({ originCode }) => invalidateAccepted(originCode),
  });
  const cancelRecovery = useStockAnalysisTerminalRecovery({
    originCode: flow.variables?.originCode,
    originScope: flow.variables?.originScope,
    taskId: flow.taskId,
    taskStatus: flow.taskStatus,
  });

  useEffect(() => {
    const originCode = flow.variables?.originCode;
    const originScope = flow.variables?.originScope;
    if (!flow.done || flow.taskId == null || !originCode || !originScope) return;
    const completionKey = `${originScope}:${originCode}:${flow.taskId}`;
    if (invalidatedDoneTaskRef.current === completionKey) return;
    invalidatedDoneTaskRef.current = completionKey;
    invalidateDone(originCode);
  }, [flow.done, flow.taskId, flow.variables, invalidateDone]);

  const start = flow.mutate;
  const mutate = useCallback(() => {
    cancelRecovery();
    return start({ originCode: code ?? "", originScope: scope });
  }, [cancelRecovery, code, scope, start]);
  const failureMessage = useMemo(
    () => stockAnalysisFailureMessage(flow.failed, flow.errorSummary, flow.taskStatus),
    [flow.errorSummary, flow.failed, flow.taskStatus],
  );
  return { ...flow, mutate, failureMessage };
}
