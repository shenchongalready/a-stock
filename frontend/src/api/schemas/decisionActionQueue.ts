import { z } from "zod";

const num = z.coerce.number().finite().nullable().optional();

export const actionQueueItemSchema = z
  .object({
    id: z.union([z.number(), z.string()]),
    kind: z.string().nullish(),
    action_type: z.string().nullish(),
    ts_code: z.string().nullish(),
    name: z.string().nullish(),
    title: z.string().nullish(),
    message: z.string().nullish(),
    status: z.string().nullish(),
    priority: num,
    value: num,
    source_type: z.string().nullish(),
    stock_name: z.string().nullish(),
    payload: z.record(z.string(), z.unknown()).nullish(),
    created_at: z.string().nullish(),
  })
  .passthrough();
export type ActionQueueItem = z.infer<typeof actionQueueItemSchema>;

/** VERIFY 是不可写的导航项，其余分组项才拥有队列写动作。 */
export const actionItemSchema = z
  .object({
    id: z.union([z.number(), z.string()]).nullish(),
    ts_code: z.string(),
    stock_name: z.string().nullish(),
    source_type: z.string().nullish(),
    source_id: z.union([z.number(), z.string()]).nullish(),
    action: z.string(),
    priority: num,
    status: z.string().nullish(),
    payload: z.record(z.string(), z.unknown()).nullish(),
    due_at: z.string().nullish(),
    created_at: z.string().nullish(),
    actionable: z.boolean().default(true),
  })
  .passthrough();
export type ActionItem = z.infer<typeof actionItemSchema>;

export const actionQueueGroupSchema = z
  .object({ key: z.string(), count: z.coerce.number(), top: z.array(actionItemSchema).default([]) })
  .passthrough();
export type ActionQueueGroup = z.infer<typeof actionQueueGroupSchema>;

export const actionQueueGroupedSchema = z.object({ groups: z.array(actionQueueGroupSchema).default([]) }).passthrough();
export type ActionQueueGrouped = z.infer<typeof actionQueueGroupedSchema>;

export const actionQueueWriteStatusSchema = z.enum(["ACKED", "DONE", "DISMISSED"]);
export type ActionQueueWriteStatus = z.infer<typeof actionQueueWriteStatusSchema>;
export const actionQueueWriteResponseSchema = z
  .object({ id: z.number().int().positive(), status: actionQueueWriteStatusSchema })
  .passthrough()
  .transform(({ id, status }) => ({ id, status }));
export type ActionQueueWriteResponse = z.infer<typeof actionQueueWriteResponseSchema>;

export const actionQueueConflictDetailSchema = z
  .object({
    code: z.literal("ACTION_QUEUE_STATE_CONFLICT"),
    action_id: z.number().int().positive(),
    current_status: z.enum(["PENDING", "ACKED", "DONE", "DISMISSED"]),
    requested_status: actionQueueWriteStatusSchema,
  })
  .strict();
