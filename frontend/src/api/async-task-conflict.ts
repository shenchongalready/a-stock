import { ApiError } from "./client";
import { asyncTaskConflictResponseSchema } from "./schemas/tasks";

export type AsyncTaskConflict = {
  taskId: string;
  message: "同一资源已有任务运行中";
  actionLabel: "查看进行中任务";
};

type DispatchLike = {
  task?: { id?: string | number | null } | null;
  dispatch?: unknown;
} | null | undefined;

const EXISTING_TASK_ID = /(?:^|\s)existing_task_id=([A-Za-z0-9._:-]+)/;

/** 只认 K-8 的 409 detail；其他 409/错误继续走原错误态，避免误接未知任务。 */
export function parseAsyncTaskConflict(error: unknown): AsyncTaskConflict | null {
  if (!(error instanceof ApiError) || error.status !== 409) return null;
  const parsed = asyncTaskConflictResponseSchema.safeParse({ detail: error.detail });
  if (!parsed.success) return null;
  const taskId = parsed.data.detail.match(EXISTING_TASK_ID)?.[1];
  if (!taskId) return null;
  return { taskId, message: "同一资源已有任务运行中", actionLabel: "查看进行中任务" };
}

/** 成功/同参复用优先 task.id；兼容旧 dispatch.task_id；异参 409 再接 existing_task_id。 */
export function resolveAsyncTaskId(data: DispatchLike, error?: unknown): string | null {
  const dispatchTaskId =
    data?.dispatch && typeof data.dispatch === "object" && "task_id" in data.dispatch
      ? (data.dispatch as { task_id?: unknown }).task_id
      : null;
  const compatibleDispatchId = typeof dispatchTaskId === "string" || typeof dispatchTaskId === "number" ? dispatchTaskId : null;
  const rawId = data?.task?.id ?? compatibleDispatchId ?? parseAsyncTaskConflict(error)?.taskId ?? null;
  return rawId == null ? null : String(rawId);
}
