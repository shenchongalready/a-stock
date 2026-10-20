import { useEffect, useRef } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { z } from "zod";
import { api } from "../client";
import { parseOr, parseStrict } from "../schemas/common";
import {
  biasAnalysisSchema,
  shadowAccountSchema,
  tradeJournalAnalyzeRequestSchema,
  type TradeJournalAnalyzeRequest,
} from "../schemas/decisionAnalysis";
import { asyncTaskStatusSchema } from "../schemas/tasks";
import { useAsyncTaskMutation } from "./asyncTaskMutation";
import { STALE } from "./staleTimes";

export const TRADE_JOURNAL_UPLOAD_TIMEOUT_MS = 120_000;
const BIAS_TASK_SCOPE = "trade-journal-analysis";

function createTradeJournalFormData(input: TradeJournalAnalyzeRequest) {
  const parsed = parseStrict(tradeJournalAnalyzeRequestSchema, input);
  const formData = new FormData();
  formData.append("file", parsed.file);
  formData.append("account_id", String(parsed.account_id));
  formData.append("persist_reviews", "true");
  return formData;
}

/** 上传只轮询响应或 409 指向的精确 task，终态才消费 result。 */
export function useBiasAnalysisFlow(pollMs = 2000) {
  const queryClient = useQueryClient();
  const invalidatedTaskRef = useRef<string | null>(null);
  const flow = useAsyncTaskMutation<TradeJournalAnalyzeRequest>({
    scope: BIAS_TASK_SCOPE,
    dispatch: (body) =>
      api.post<unknown>(
        "/trade-journal/analyze",
        createTradeJournalFormData(body),
        undefined,
        { timeoutMs: TRADE_JOURNAL_UPLOAD_TIMEOUT_MS },
      ),
    acceptedMessage: "已上传流水并发起分析,完成后保存账户复盘",
    errorMessage: "发起行为分析失败",
    pollMs,
    onAccepted: () => void queryClient.invalidateQueries({ queryKey: ["tasks"] }),
  });
  const cachedTask = flow.taskId == null
    ? null
    : queryClient.getQueryData<unknown>(["async-task", BIAS_TASK_SCOPE, flow.taskId]);
  const task = asyncTaskStatusSchema.safeParse(cachedTask);
  const result = flow.done && task.success ? biasAnalysisSchema.safeParse(task.data.result) : null;
  const analysis = result?.success ? result.data : null;
  const resultError = flow.done && !analysis ? "分析任务已完成，但结果格式无法识别，请人工重试" : null;

  useEffect(() => {
    if (!flow.done || flow.taskId == null) return;
    const taskKey = String(flow.taskId);
    if (invalidatedTaskRef.current === taskKey) return;
    invalidatedTaskRef.current = taskKey;
    void queryClient.invalidateQueries({ queryKey: ["tasks"] });
    void queryClient.invalidateQueries({ queryKey: ["portfolio", "reviews"] });
  }, [flow.done, flow.taskId, queryClient]);

  const reset = () => {
    invalidatedTaskRef.current = null;
    flow.reset();
  };
  const accountRequiredError = flow.failed && /account_id|required.*account/i.test(flow.errorSummary ?? "");
  return {
    start: (body: TradeJournalAnalyzeRequest) => flow.mutate(body),
    reset,
    running: flow.running,
    failed: flow.failed || Boolean(resultError),
    done: flow.done && Boolean(analysis),
    taskId: flow.taskId,
    conflict: flow.conflict,
    errorSummary: resultError ?? flow.errorSummary,
    accountRequiredError,
    analysis,
  };
}

const SHADOW_FALLBACK = { rules: [], equity: [], compare: [], available: false };
const strOrNumId = z.union([z.number(), z.string()]);
export const shadowDispatchSchema = z
  .object({ task: z.object({ id: strOrNumId.nullish() }).passthrough().nullish(), dispatch: z.unknown().nullish() })
  .passthrough();
export const shadowTaskSchema = z
  .object({
    id: strOrNumId.nullish(),
    status: z.string().nullish(),
    error_summary: z.string().nullish(),
    result: z.object({ shadow_account_id: strOrNumId.nullish() }).passthrough().nullish(),
  })
  .passthrough();
const SHADOW_TASK_SCOPE = "shadow-account-analysis";
export type ShadowAnalysisUpload = { file_content_base64: string; file_name: string };

/** Shadow 保留 Base64 JSON 契约，并复用公共精确 task 状态机。 */
export function useShadowAnalysisFlow(pollMs = 2000) {
  const queryClient = useQueryClient();
  const flow = useAsyncTaskMutation<ShadowAnalysisUpload>({
    scope: SHADOW_TASK_SCOPE,
    dispatch: (body) =>
      api.post<unknown>("/shadow-account/analyze", body, undefined, { timeoutMs: TRADE_JOURNAL_UPLOAD_TIMEOUT_MS }),
    acceptedMessage: "影子账户分析已派发",
    errorMessage: "影子账户分析派发失败",
    pollMs,
  });
  const cachedTask = flow.taskId == null
    ? null
    : queryClient.getQueryData<unknown>(["async-task", SHADOW_TASK_SCOPE, flow.taskId]);
  const task = shadowTaskSchema.safeParse(cachedTask);
  const shadowId = flow.done && task.success ? task.data.result?.shadow_account_id ?? null : null;
  const timedOut = flow.errorSummary === "任务等待超时";
  return {
    start: (body: ShadowAnalysisUpload) => flow.mutate(body),
    continueTask: () => flow.taskId == null
      ? Promise.resolve()
      : queryClient.resetQueries({ queryKey: ["async-task", SHADOW_TASK_SCOPE, flow.taskId], exact: true }),
    running: flow.running,
    failed: flow.failed,
    timedOut,
    errorSummary: timedOut ? "分析超时" : flow.errorSummary,
    shadowId,
    conflict: flow.conflict,
  };
}

export function useShadowAccountById(id: string | number | undefined) {
  return useQuery({
    queryKey: ["shadow-account", id],
    enabled: id != null,
    queryFn: ({ signal }) => api.get<unknown>(`/shadow-account/${id}`, undefined, { signal }).then((data) => parseOr(shadowAccountSchema, data, SHADOW_FALLBACK)),
    staleTime: STALE.analysis,
  });
}
