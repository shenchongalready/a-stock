import { useEffect } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { api, LONG_TIMEOUT_MS } from "../client";
import { useAsyncTaskMutation } from "./asyncTaskMutation";

/** POST /admin/data-sync/catch-up/async → 单任务续轮询(K-8 409 亦接 existing task)。 */
export function useTriggerSync() {
  const queryClient = useQueryClient();
  const flow = useAsyncTaskMutation<void>({
    scope: "ops-catch-up",
    dispatch: () => api.post<unknown>("/admin/data-sync/catch-up/async", {}, undefined, { timeoutMs: LONG_TIMEOUT_MS }),
    acceptedMessage: "已触发同步",
    errorMessage: "触发同步失败",
    onAccepted: () => void queryClient.invalidateQueries({ queryKey: ["ops", "data-sync"] }),
  });
  useEffect(() => {
    if (flow.done) void queryClient.invalidateQueries({ queryKey: ["ops", "data-sync"] });
  }, [flow.done, queryClient]);
  return flow;
}

/** FE-050/051:异步刷新 coverage snapshot;POST 一次后轮询 task.id/409 existing_task_id。 */
export function useRefreshCoverageSnapshot(pollMs = 2000) {
  const queryClient = useQueryClient();
  const flow = useAsyncTaskMutation<void>({
    scope: "ops-coverage-snapshot-refresh",
    dispatch: () =>
      api.post<unknown>("/admin/data-sync/coverage-snapshot/async", { force_refresh: true }, undefined, {
        timeoutMs: LONG_TIMEOUT_MS,
      }),
    acceptedMessage: "审计快照刷新已发起",
    errorMessage: "审计快照刷新派发失败",
    pollMs,
  });
  useEffect(() => {
    if (flow.done) void queryClient.invalidateQueries({ queryKey: ["ops", "data-sync"] });
  }, [flow.done, queryClient]);
  const start = () => {
    if (flow.running) return;
    if (flow.taskId) {
      queryClient.removeQueries({ queryKey: ["async-task", "ops-coverage-snapshot-refresh", flow.taskId], exact: true });
    }
    flow.reset();
    void flow.mutate();
  };
  return {
    start,
    running: flow.running,
    failed: flow.failed,
    errorSummary: flow.errorSummary === "任务等待超时" ? "刷新任务等待超时" : flow.errorSummary,
    conflict: flow.conflict,
  };
}
