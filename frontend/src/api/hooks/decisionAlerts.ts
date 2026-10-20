import { useCallback } from "react";
import { useMutation, useQuery, useQueryClient, type MutateOptions } from "@tanstack/react-query";
import { toast } from "sonner";
import { api } from "../client";
import { parseStrict } from "../schemas/common";
import {
  alertRuleCreateSchema,
  alertRulePageSchema,
  alertRuleSchema,
  alertRuleUpdateSchema,
  type AlertRule,
  type AlertRuleCreateInput,
  type AlertRuleUpdateInput,
} from "../schemas/decisionAlerts";
import { PublicHttpError, toPublicError } from "@/lib/publicError";
import { useSingleFlight } from "@/lib/useSingleFlight";
import { STALE } from "./staleTimes";

function alertErrorMessage(error: unknown, fallback: string): string {
  return error instanceof PublicHttpError ? error.message : fallback;
}

export function useAlertRules(params?: Record<string, unknown>) {
  return useQuery({
    queryKey: ["alert-rules", params ?? null],
    queryFn: ({ signal }) => api.get<unknown>("/alert-rules", params, { signal }).then((data) => parseStrict(alertRulePageSchema, data)),
    staleTime: STALE.analysis,
  });
}

export function useCreateAlertRule() {
  const queryClient = useQueryClient();
  const { run: runSingleFlight } = useSingleFlight();
  const fallback = "创建预警规则失败";
  const mutation = useMutation({
    mutationFn: async (input: AlertRuleCreateInput) => {
      try {
        const data = await api.post<unknown>("/alert-rules", alertRuleCreateSchema.parse(input));
        return parseStrict(alertRuleSchema, data);
      } catch (error) {
        throw toPublicError(error, fallback);
      }
    },
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ["alert-rules"] });
      toast.success("预警规则已创建");
    },
    onError: (error) => toast.error(alertErrorMessage(error, fallback)),
  });
  type CreateOptions = MutateOptions<AlertRule, Error, AlertRuleCreateInput>;
  const mutateAsync = useCallback((
    input: AlertRuleCreateInput,
    scopeOrOptions?: string | CreateOptions,
    scopedOptions?: CreateOptions,
  ) => {
    const scope = typeof scopeOrOptions === "string" ? scopeOrOptions : "alert-create:default";
    const options = typeof scopeOrOptions === "string" ? scopedOptions : scopeOrOptions;
    return runSingleFlight(scope, () => mutation.mutateAsync(input, options));
  }, [mutation, runSingleFlight]);
  const mutate = useCallback((
    input: AlertRuleCreateInput,
    scopeOrOptions?: string | CreateOptions,
    scopedOptions?: CreateOptions,
  ) => {
    void mutateAsync(input, scopeOrOptions, scopedOptions).catch(() => undefined);
  }, [mutateAsync]);
  return { ...mutation, mutate, mutateAsync };
}

export function useUpdateAlertRule() {
  const queryClient = useQueryClient();
  const fallback = "更新预警规则失败";
  return useMutation({
    mutationFn: async ({ id, patch }: { id: string | number; patch: AlertRuleUpdateInput }) => {
      try {
        const originRuleId = id;
        const originPatch = alertRuleUpdateSchema.parse(patch);
        const data = await api.patch<unknown>(`/alert-rules/${originRuleId}`, originPatch);
        return parseStrict(alertRuleSchema, data);
      } catch (error) {
        throw toPublicError(error, fallback);
      }
    },
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ["alert-rules"] });
      toast.success("预警规则已更新");
    },
    onError: (error) => toast.error(alertErrorMessage(error, fallback)),
  });
}

export function useDeleteAlertRule() {
  const queryClient = useQueryClient();
  const fallback = "删除预警规则失败";
  return useMutation({
    mutationFn: async (id: string | number) => {
      try {
        return await api.del<unknown>(`/alert-rules/${id}`);
      } catch (error) {
        throw toPublicError(error, fallback);
      }
    },
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ["alert-rules"] });
      toast.success("预警规则已删除");
    },
    onError: (error) => toast.error(alertErrorMessage(error, fallback)),
  });
}
