import { z } from "zod";

/** K-8 异步任务公共边界:dispatch 成功/复用、409 detail 与单任务查询。 */
export const asyncTaskIdSchema = z.union([z.string(), z.number()]);

export const asyncTaskConflictResponseSchema = z
  .object({ detail: z.string() })
  .passthrough();

export const asyncTaskDispatchSchema = z
  .object({
    task: z.object({ id: asyncTaskIdSchema }).passthrough(),
    // single-flight 同参复用时 dispatch 可为 null;task.id 才是权威续轮询 id。
    dispatch: z.object({ task_id: asyncTaskIdSchema.nullish() }).passthrough().nullish(),
  })
  .passthrough();

export const asyncTaskStatusSchema = z
  .object({
    id: asyncTaskIdSchema.nullish(),
    status: z.string().nullish(),
    error_summary: z.string().nullish(),
    result: z.unknown().nullish(),
  })
  .passthrough();

export type AsyncTaskDispatch = z.infer<typeof asyncTaskDispatchSchema>;
export type AsyncTaskStatus = z.infer<typeof asyncTaskStatusSchema>;
