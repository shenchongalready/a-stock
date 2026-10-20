import type { QueryClient } from "@tanstack/react-query";
import { toast } from "sonner";
import { api } from "../client";
import {
  actionQueueWriteResponseSchema,
  type ActionQueueWriteResponse,
} from "../schemas/decision";
import {
  ActionQueuePublicError,
  publicActionQueueError,
  type ActionQueueIntent,
} from "./actionQueueActionErrors";

const locks = new WeakMap<QueryClient, Map<string, Promise<ActionQueueWriteResponse>>>();

function clientLocks(client: QueryClient) {
  const current = locks.get(client);
  if (current) return current;
  const created = new Map<string, Promise<ActionQueueWriteResponse>>();
  locks.set(client, created);
  return created;
}

function refreshActionQueue(client: QueryClient) {
  void client.invalidateQueries({ queryKey: ["action-queue"], refetchType: "active" });
}

async function performAction(client: QueryClient, intent: ActionQueueIntent) {
  try {
    const data = intent.status === "ACKED"
      ? await api.post<unknown>(`/action-queue/${intent.id}/ack`, {})
      : await api.post<unknown>(`/action-queue/${intent.id}/resolve`, { status: intent.status });
    const parsed = actionQueueWriteResponseSchema.safeParse(data);
    if (!parsed.success || String(parsed.data.id) !== String(intent.id) || parsed.data.status !== intent.status) {
      throw new ActionQueuePublicError("待办状态响应异常，已刷新列表", true);
    }
    refreshActionQueue(client);
    toast.success(intent.status === "ACKED" ? "已确认" : intent.status === "DONE" ? "已完成" : "已忽略");
    return parsed.data;
  } catch (error) {
    const safe = publicActionQueueError(error, intent);
    if (safe.refresh) refreshActionQueue(client);
    toast.error(safe.message);
    throw safe;
  }
}

export function runActionQueueAction(client: QueryClient, intent: ActionQueueIntent) {
  const active = clientLocks(client);
  const key = String(intent.id);
  const existing = active.get(key);
  if (existing) return existing;
  const promise: Promise<ActionQueueWriteResponse> = performAction(client, intent).finally(() => {
    if (active.get(key) === promise) active.delete(key);
  });
  active.set(key, promise);
  void promise.catch(() => undefined);
  return promise;
}
