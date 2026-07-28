import { useMutation, useMutationState, useQueryClient } from "@tanstack/react-query";
import { runActionQueueAction } from "./actionQueueActionRunner";

const ACTION_QUEUE_MUTATION_KEY = ["action-queue", "write"] as const;

type ResolveActionInput = {
  id: string | number;
  status?: "DONE" | "DISMISSED";
};

export function useAckAction() {
  const client = useQueryClient();
  return useMutation({
    mutationKey: ACTION_QUEUE_MUTATION_KEY,
    mutationFn: (id: string | number) => runActionQueueAction(client, { id, status: "ACKED" }),
  });
}

export function useResolveAction() {
  const client = useQueryClient();
  return useMutation({
    mutationKey: ACTION_QUEUE_MUTATION_KEY,
    mutationFn: (input: ResolveActionInput) => runActionQueueAction(client, {
      id: input.id,
      status: input.status ?? "DONE",
    }),
  });
}

function pendingActionId(value: unknown) {
  if (typeof value === "string" || typeof value === "number") return String(value);
  if (value && typeof value === "object" && "id" in value) {
    const id = (value as { id?: unknown }).id;
    if (typeof id === "string" || typeof id === "number") return String(id);
  }
  return null;
}

export function usePendingActionQueueIds() {
  const ids = useMutationState({
    filters: { mutationKey: ACTION_QUEUE_MUTATION_KEY, status: "pending" },
    select: (mutation) => pendingActionId(mutation.state.variables),
  });
  return new Set(ids.filter((id): id is string => id !== null));
}
