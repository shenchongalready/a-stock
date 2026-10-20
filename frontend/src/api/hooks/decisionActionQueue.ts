import { useQuery } from "@tanstack/react-query";
import { api, unwrapList } from "../client";
import { parseStrict } from "../schemas/common";
import { actionQueueGroupedSchema, actionQueueItemSchema } from "../schemas/decisionActionQueue";
import { STALE } from "./staleTimes";

export { useAckAction, useResolveAction, usePendingActionQueueIds } from "./actionQueueActions";

/** Flat 队列保留给现有优先级消费方。 */
export function useActionQueue(params?: Record<string, unknown>) {
  return useQuery({
    queryKey: ["action-queue", params ?? null],
    queryFn: ({ signal }) => api.get<unknown>("/action-queue", params, { signal }).then((data) => unwrapList(data, actionQueueItemSchema)),
    staleTime: STALE.intraday,
  });
}

/** 生命周期工作台消费服务端分组信封。 */
export function useActionQueueGrouped() {
  return useQuery({
    queryKey: ["action-queue", "grouped"],
    queryFn: ({ signal }) =>
      api.get<unknown>("/action-queue", { group_by: "lifecycle" }, { signal }).then((data) => parseStrict(actionQueueGroupedSchema, data)),
    staleTime: STALE.intraday,
  });
}
