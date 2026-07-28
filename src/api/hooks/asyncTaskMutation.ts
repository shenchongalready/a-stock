import { useCallback, useEffect, useRef } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { toast } from "sonner";
import { api, ApiError, TimeoutError } from "../client";
import { parseAsyncTaskConflict, resolveAsyncTaskId } from "../async-task-conflict";
import { parseStrict } from "../schemas/common";
import { asyncTaskDispatchSchema, asyncTaskStatusSchema } from "../schemas/tasks";
import { isAbortError, isTimeoutError, publicHttpError, publicTaskErrorSummary } from "@/lib/publicError";
import { useSingleFlight } from "@/lib/useSingleFlight";

const TERMINAL = new Set(["succeeded", "success", "failed", "error", "cancelled", "canceled"]);
const FAILED = new Set(["failed", "error", "cancelled", "canceled"]);
const MAX_POLLS = 45;

function safeAsyncError(error: unknown, fallback: string): unknown {
  if (isAbortError(error)) return new DOMException("请求已取消", "AbortError");
  if (isTimeoutError(error)) {
    const timeoutMs = typeof (error as { timeoutMs?: unknown }).timeoutMs === "number" ? (error as { timeoutMs: number }).timeoutMs : 20_000;
    return new TimeoutError(timeoutMs);
  }
  const conflict = parseAsyncTaskConflict(error);
  if (conflict && error instanceof ApiError) {
    return new ApiError(error.message, error.status, `task already running with different parameters: existing_task_id=${conflict.taskId}`);
  }
  if (error instanceof ApiError) return new ApiError(error.message, error.status, publicHttpError(error.status, error.detail));
  return new Error(fallback);
}

export function normalizeAsyncTaskStatus(status: string | null | undefined): string | null {
  const normalized = status?.trim().toLowerCase();
  return normalized ? normalized : null;
}

type Options<TVariables> = {
  scope: string;
  scopeForVariables?: (variables: TVariables) => string;
  dispatch: (variables: TVariables) => Promise<unknown>;
  acceptedMessage: string;
  errorMessage: string;
  pollMs?: number;
  onAccepted?: (variables: TVariables) => void;
};

function useAsyncTaskDispatch<TVariables>({
  scope,
  scopeForVariables,
  dispatch: dispatchRequest,
  acceptedMessage,
  errorMessage,
  onAccepted,
}: Options<TVariables>) {
  const currentScopeRef = useRef(scope);
  const scopeForVariablesRef = useRef(scopeForVariables);
  const onAcceptedRef = useRef(onAccepted);
  currentScopeRef.current = scope;
  scopeForVariablesRef.current = scopeForVariables;
  onAcceptedRef.current = onAccepted;
  const resolveScope = useCallback(
    (variables: TVariables) => scopeForVariablesRef.current?.(variables) ?? currentScopeRef.current,
    [],
  );
  const { run: runSingleFlight } = useSingleFlight();
  const mutation = useMutation({
    mutationFn: async (variables: TVariables) => {
      try {
        return parseStrict(asyncTaskDispatchSchema, await dispatchRequest(variables));
      } catch (error) {
        throw safeAsyncError(error, errorMessage);
      }
    },
    retry: false,
    onSuccess: (_data, variables) => {
      if (resolveScope(variables) === currentScopeRef.current) toast.success(acceptedMessage);
      onAcceptedRef.current?.(variables);
    },
    onError: (error, variables) => {
      if (resolveScope(variables) !== currentScopeRef.current) return;
      if (isAbortError(error)) return;
      const conflict = parseAsyncTaskConflict(error);
      if (conflict) toast.info(`${conflict.message} · ${conflict.actionLabel}`);
      else toast.error(errorMessage);
    },
  });
  const mutateAsync = mutation.mutateAsync;
  const mutate = useCallback(
    (variables: TVariables) => {
      // RQ 的 isPending 要到下一次渲染才可见；ref 在首调用栈内同步占位，堵住同 tick/50ms 连点。
      // 错误仍由 mutation onError/state 承接；这里吞掉返回 promise 的 rejection，保持旧 mutate 可被事件处理器直接忽略。
      const requestScope = resolveScope(variables);
      return runSingleFlight(requestScope, () => mutateAsync(variables).catch(() => undefined));
    },
    [mutateAsync, resolveScope, runSingleFlight],
  );

  // scope 改变即忘掉旧 observer 状态；旧 dispatch 回调仍按 variables 里的不可变 scope 收口，
  // 但不会在新 scope 复活 running/conflict 或继续旧 task 轮询。
  const previousScopeRef = useRef(scope);
  const resetMutation = mutation.reset;
  useEffect(() => {
    if (previousScopeRef.current === scope) return;
    previousScopeRef.current = scope;
    resetMutation();
  }, [resetMutation, scope]);

  const mutationScope = mutation.variables === undefined ? scope : resolveScope(mutation.variables);
  const scopeMatches = mutationScope === scope;
  const rawConflict = parseAsyncTaskConflict(mutation.error);
  const conflict = scopeMatches ? rawConflict : null;
  const dispatchDetail =
    scopeMatches && !conflict && mutation.error instanceof ApiError && typeof mutation.error.detail === "string"
      ? mutation.error.detail
      : scopeMatches && isTimeoutError(mutation.error)
        ? "请求超时"
        : null;
  const rawTaskId = resolveAsyncTaskId(mutation.data, mutation.error);
  const taskId = scopeMatches ? rawTaskId : null;
  return { mutation, mutate, scopeMatches, conflict, dispatchDetail, taskId };
}

function useAsyncTaskPolling(scope: string, taskId: string | number | null, pollMs: number) {
  const queryClient = useQueryClient();
  const task = useQuery({
    queryKey: ["async-task", scope, taskId],
    enabled: taskId != null,
    queryFn: async ({ signal }) => {
      try {
        const parsed = parseStrict(asyncTaskStatusSchema, await api.get<unknown>(`/tasks/${encodeURIComponent(taskId!)}`, undefined, { signal }));
        const status = normalizeAsyncTaskStatus(parsed.status);
        if (status != null && FAILED.has(status)) {
          return { ...parsed, result: null, error_summary: publicTaskErrorSummary(status, parsed.error_summary) };
        }
        return parsed;
      } catch (error) {
        throw safeAsyncError(error, "任务状态读取失败");
      }
    },
    refetchInterval: (query) => {
      const nextStatus = normalizeAsyncTaskStatus(query.state.data?.status);
      if ((nextStatus != null && TERMINAL.has(nextStatus)) || query.state.dataUpdateCount >= MAX_POLLS) return false;
      return pollMs;
    },
    staleTime: 0,
  });
  const taskStatus = normalizeAsyncTaskStatus(task.data?.status);
  const done = taskStatus === "succeeded" || taskStatus === "success";
  const polls = taskId ? (queryClient.getQueryState(["async-task", scope, taskId])?.dataUpdateCount ?? 0) : 0;
  // 订阅 fetchStatus，确保结构相同的连续 running 响应也在每拍落稳后重算 dataUpdateCount；paused 不误判超时。
  const timedOut = taskId != null && task.fetchStatus === "idle" && (taskStatus == null || !TERMINAL.has(taskStatus)) && polls >= MAX_POLLS;
  const failed = task.isError || (taskStatus != null && FAILED.has(taskStatus)) || timedOut;
  return { task, taskStatus, done, timedOut, failed };
}

/** 原先无单任务轮询的 dispatch 按钮共用:POST 一次 → task.id/409 id → GET /tasks/{id}。 */
export function useAsyncTaskMutation<TVariables>(options: Options<TVariables>) {
  const { scope, pollMs = 2000 } = options;
  const dispatch = useAsyncTaskDispatch(options);
  const polling = useAsyncTaskPolling(scope, dispatch.taskId, pollMs);
  const dispatchAborted = dispatch.scopeMatches && isAbortError(dispatch.mutation.error);
  const dispatchFailed = dispatch.scopeMatches && !dispatch.conflict && dispatch.mutation.isError && !dispatchAborted;
  const failed = dispatchFailed || polling.failed;
  const running = (dispatch.scopeMatches && dispatch.mutation.isPending)
    || (dispatch.taskId != null && !polling.done && !failed);

  return {
    mutate: dispatch.mutate,
    reset: dispatch.mutation.reset,
    isPending: running,
    running,
    isError: failed,
    failed,
    done: polling.done,
    taskId: dispatch.taskId,
    /** 仅来自当前 scope 的已解析服务端 task；客户端错误/无 task 时为 null。 */
    taskStatus: polling.taskStatus,
    conflict: dispatch.conflict,
    variables: dispatch.scopeMatches ? dispatch.mutation.variables : undefined,
    errorSummary: polling.timedOut
      ? "任务等待超时"
      : polling.task.data?.error_summary
        ?? (polling.task.isError ? "任务状态读取失败，请重试" : dispatch.dispatchDetail),
  };
}
