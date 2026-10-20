import { ApiError } from "../client";
import { actionQueueConflictDetailSchema, type ActionQueueWriteStatus } from "../schemas/decision";

export type ActionQueueIntent = {
  id: string | number;
  status: ActionQueueWriteStatus;
};

export class ActionQueuePublicError extends Error {
  readonly refresh: boolean;

  constructor(message: string, refresh = false) {
    super(message);
    this.name = "ActionQueuePublicError";
    this.refresh = refresh;
  }
}

function matchesConflict(detail: unknown, intent: ActionQueueIntent) {
  const parsed = actionQueueConflictDetailSchema.safeParse(detail);
  return parsed.success
    && String(parsed.data.action_id) === String(intent.id)
    && parsed.data.requested_status === intent.status;
}

export function publicActionQueueError(error: unknown, intent: ActionQueueIntent) {
  if (error instanceof ActionQueuePublicError) return error;
  if (error instanceof ApiError && error.status === 409) {
    return new ActionQueuePublicError(
      matchesConflict(error.detail, intent)
        ? "待办状态已变化，已刷新列表"
        : "待办操作发生冲突，已刷新列表",
      true,
    );
  }
  if (error instanceof ApiError && error.status === 404) {
    return new ActionQueuePublicError("待办已不存在或不可访问，已刷新列表", true);
  }
  return new ActionQueuePublicError("待办操作失败，请稍后重试");
}
