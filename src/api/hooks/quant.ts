import { useEffect, useRef } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { api, LONG_TIMEOUT_MS } from "../client";
import { parseStrict } from "../schemas/common";
import {
  quantFactorCatalogSchema,
  quantBacktestRunLookupSchema,
  backtestRunsListSchema,
  backtestCreateSchema,
  benchDispatchSchema,
  benchTaskSchema,
  type BacktestCreate,
  type BenchDispatch,
  type BenchTask,
  type FactorIcSeries,
} from "../schemas/quant";
import { STALE } from "./staleTimes";
import { parseAsyncTaskConflict, resolveAsyncTaskId, type AsyncTaskConflict } from "../async-task-conflict";
import { useAsyncTaskMutation } from "./asyncTaskMutation";
import { useSingleFlight } from "@/lib/useSingleFlight";

/** GET /quant/factors(因子目录)。 */
export function useQuantFactors(params?: Record<string, unknown>) {
  return useQuery({
    queryKey: ["quant", "factors", params ?? null],
    queryFn: ({ signal }) => api.get<unknown>("/quant/factors", params, { signal }).then((d) => parseStrict(quantFactorCatalogSchema, d)),
    staleTime: STALE.reference,
  });
}

/** task 终态集合(轮询到这些停;非终态继续 2s 轮询)。 */
const TERMINAL = new Set(["succeeded", "success", "failed", "error", "cancelled", "canceled"]);
const FAILED = new Set(["failed", "error", "cancelled", "canceled"]);
export const MAX_POLLS = 45; // ~90s 超时上限,防无限轮询

/**
 * FE-FIX-004:真超时判定(纯函数·可测)——非终态且轮询已达上限。
 * 关键:**用 dataUpdateCount(轮询次数)判超时**,不用 fetchStatus——后者在两次轮询的 2s 间隙也是 idle,
 * running 期间会被误判超时→瞬时闪「读取失败」。running(非终态)且 polls<MAX_POLLS → 未超时(应显 loading)。
 */
export function isBenchTimedOut(status: string, polls: number, maxPolls: number = MAX_POLLS): boolean {
  return !TERMINAL.has((status ?? "").toLowerCase()) && polls >= maxPolls;
}

/**
 * FE-FIX-002:因子 IC 时序 = **异步 task**(Codex 真环境契约)。
 * A:`POST /quant/factors/bench {factor_ids:[id]}` → `task.id`(只发一次);
 * B:轮询 `GET /tasks/{id}` 到终态 → 只消费 `result.factors[factor_id]` 的 `ic_series`。
 * 合成 DataBlock 兼容形状(五态:queued/running=loading、failed/超时=error、succeeded 空=空态)。
 * ★F-P0-1 止血(FE-PERF-AUDIT):bench 是**后端重算 + 写快照**,不是只读——`enabled` 显式必传,
 * 仅用户点「查看 IC」后才 POST;禁挂载/选中自动触发(30 天 55 次意外重算教训)。
 * 后端只读 IC 端点 + 幂等键 ready 后(BE-HANDOFF-016)切「只读展示 + 独立重算按钮」。
 */
/** IC 卡底部四格统计(bench result.factors[]·ir/win_rate 后端暂缺→ nullish)。 */
export type BenchFactorStats = { ic_mean?: number | null; rank_ic_mean?: number | null; ir?: number | null; win_rate?: number | null; top_bottom_spread?: number | null; sample_size?: number | null };
type BenchDispatchAttempt = { response: BenchDispatch; conflict: AsyncTaskConflict | null };
type BenchFactor = NonNullable<BenchTask["result"]>["factors"][number];

function projectBenchFactor(factors: BenchFactor[], factorId: string | undefined, succeeded: boolean) {
  const match = succeeded ? factors.find((factor) => factor.factor_id === factorId) : undefined;
  const identityMismatch = succeeded && match == null;
  if (!succeeded || !match) return { data: undefined, identityMismatch };
  const points = (match.ic_series ?? []).filter((point) => point.ic != null);
  const stats: BenchFactorStats = {
    ic_mean: match.ic_mean ?? null,
    rank_ic_mean: match.rank_ic_mean ?? null,
    ir: match.ir ?? null,
    win_rate: match.win_rate ?? null,
    top_bottom_spread: match.top_bottom_spread ?? null,
    sample_size: match.sample_size ?? null,
  };
  const data = { factor: factorId, points, available: points.length > 0, stats };
  return { data, identityMismatch };
}

export function useFactorIcSeries(factorId: string | undefined, enabled: boolean): {
  data: (FactorIcSeries & { stats?: BenchFactorStats }) | undefined;
  isPending: boolean;
  isError: boolean;
  isFetching: boolean;
  refetch: () => void;
  conflict: AsyncTaskConflict | null;
} {
  const qc = useQueryClient();
  const { run: runSingleFlight } = useSingleFlight();
  // A:派发 bench task(staleTime Infinity + retry:false → 只发一次、422 快失败)。
  const dispatch = useQuery({
    queryKey: ["quant", "factor-bench-dispatch", factorId],
    // F-P0-1:enabled 由调用方显式给(用户点「查看 IC」),不随 factorId 存在自动 POST。
    enabled: enabled && !!factorId,
    // MSW-MIRROR ⑦核记(2026-07-14 POST dump):真形 data={task:{id,...完整 task 行},dispatch:null}——
    // client 解 {success,data} 后 benchDispatchSchema.task.id 直取 ✓ 解包对齐,无需改。
    queryFn: () => {
      if (!factorId) throw new Error("factor id is required for bench dispatch");
      const originFactorId = factorId;
      // 同 factor 的显式 refetch 共用整段派发；不同 factor 各自 POST，绝不复用别的 task。
      return runSingleFlight(originFactorId, () => api
        .post<unknown>("/quant/factors/bench", { factor_ids: [originFactorId] }, undefined, { timeoutMs: LONG_TIMEOUT_MS })
        .then((data): BenchDispatchAttempt => ({ response: parseStrict(benchDispatchSchema, data), conflict: null }))
        .catch((error: unknown) => {
          const conflict = parseAsyncTaskConflict(error);
          if (!conflict) throw error;
          // 409 已有明确 task id = 可继续的成功分支；转为缓存成功态，避免 remount 自动重发 POST。
          return {
            response: parseStrict(benchDispatchSchema, { task: { id: conflict.taskId }, dispatch: null }),
            conflict,
          };
        }));
    },
    staleTime: Infinity,
    retry: false,
  });
  const conflict = dispatch.data?.conflict ?? null;
  const taskId = resolveAsyncTaskId(dispatch.data?.response, dispatch.error);

  // B:轮询 task(终态或达轮询上限停)。
  const task = useQuery({
    queryKey: ["quant", "factor-bench-task", factorId, taskId],
    enabled: taskId != null,
    queryFn: ({ signal }) => api.get<unknown>(`/tasks/${taskId}`, undefined, { signal }).then((d) => parseStrict(benchTaskSchema, d)),
    refetchInterval: (q) => {
      const s = (q.state.data?.status ?? "").toLowerCase();
      if (TERMINAL.has(s)) return false;
      if (q.state.dataUpdateCount >= MAX_POLLS) return false; // 超时停
      return 2000;
    },
    staleTime: 0,
  });

  const status = (task.data?.status ?? "").toLowerCase();
  const failed = FAILED.has(status);
  const succeeded = status === "succeeded" || status === "success";
  // FE-FIX-004:真超时用轮询次数 dataUpdateCount(与 refetchInterval 停轮询同条件·从 query state 读),别用 fetchStatus(间隙误判)。
  const polls = (taskId != null ? qc.getQueryState(["quant", "factor-bench-task", factorId, taskId])?.dataUpdateCount : 0) ?? 0;
  const timedOut = taskId != null && isBenchTimedOut(status, polls);

  const factors = task.data?.result?.factors ?? [];
  const { data, identityMismatch } = projectBenchFactor(factors, factorId, succeeded);

  const isError = dispatch.isError || task.isError || failed || timedOut || identityMismatch;
  const isPending = enabled && !!factorId && !isError && data === undefined; // posting / queued / running(未触发=idle 非 pending)
  const refetch = () => {
    dispatch.refetch();
    if (taskId != null) task.refetch();
  };
  return { data, isPending, isError, isFetching: dispatch.isFetching || task.isFetching, refetch, conflict };
}

/** POST 真形 → task.id/409 → /tasks/{id} 轮询;完成后用 task id 查嵌套 run 详情。 */
export function useCreateBacktest(pollMs = 2000) {
  const queryClient = useQueryClient();
  const invalidatedTasks = useRef(new Set<string>());
  const flow = useAsyncTaskMutation<BacktestCreate>({
    scope: "quant-backtest",
    dispatch: (body) =>
      api.post<unknown>("/quant/backtest/runs", parseStrict(backtestCreateSchema, body), undefined, { timeoutMs: LONG_TIMEOUT_MS }),
    acceptedMessage: "回测任务已发起",
    errorMessage: "发起回测失败",
    pollMs,
  });
  useEffect(() => {
    if (!flow.done || flow.taskId == null) return;
    const taskKey = String(flow.taskId);
    if (invalidatedTasks.current.has(taskKey)) return;
    invalidatedTasks.current.add(taskKey);
    void queryClient.invalidateQueries({ queryKey: ["quant", "backtest-runs"], refetchType: "all" });
  }, [flow.done, flow.taskId, queryClient]);
  return flow;
}

/** GET /quant/backtest/runs/{id}(回测查询)。 */
export function useBacktestRun(identifier: string | number | undefined) {
  return useQuery({
    queryKey: ["quant", "backtest", identifier],
    enabled: identifier != null,
    queryFn: ({ signal }) =>
      api.get<unknown>(`/quant/backtest/runs/${identifier}`, undefined, { signal }).then((d) => parseStrict(quantBacktestRunLookupSchema, d)),
    staleTime: STALE.analysis,
  });
}

/**
 * FE-CONSUME-001 a:回测历史列表(`GET /quant/backtest/runs?ts_code=&status=&limit=&offset=` · FE-HANDOFF-036 #1)。
 * `ts_backtest_runs` 仅存 completed;`status≠completed` 返空(在飞/失败走 `GET /tasks`)。分页 `{rows,total,limit,offset}`。
 */
export function useBacktestRuns(params?: { ts_code?: string; status?: string; limit?: number; offset?: number }) {
  return useQuery({
    queryKey: ["quant", "backtest-runs", params ?? null],
    queryFn: ({ signal }) => api.get<unknown>("/quant/backtest/runs", params, { signal }).then((d) => parseStrict(backtestRunsListSchema, d)),
    staleTime: STALE.analysis,
  });
}
