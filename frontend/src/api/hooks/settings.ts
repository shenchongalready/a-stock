import { useRef } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { toast } from "sonner";
import { api, TimeoutError } from "../client";
import { parseStrict } from "../schemas/common";
import {
  authSessionsSchema,
  llmProfileCreateSchema,
  llmProfileDeleteSchema,
  llmProfileSchema,
  llmProfilesSchema,
  llmProfileTestResultSchema,
  llmProfileUpdateSchema,
  llmProviderRegistrySchema,
  type LlmProfileCreateInput,
  type LlmProfileUpdateInput,
} from "../schemas/ops";
import { STALE } from "./staleTimes";
import { useSingleFlight } from "@/lib/useSingleFlight";

const PROFILE_KEY = ["settings", "llm-profiles"] as const;

export function useLlmProviders(enabled = true) {
  return useQuery({
    queryKey: ["settings", "llm-providers"], enabled,
    queryFn: ({ signal }) => api.get<unknown>("/config/llm/providers", undefined, { signal }).then((data) => parseStrict(llmProviderRegistrySchema, data)),
    staleTime: STALE.reference,
  });
}

export function useLlmProfiles(enabled = true) {
  return useQuery({
    queryKey: PROFILE_KEY, enabled,
    queryFn: ({ signal }) => api.get<unknown>("/config/llm/profiles", undefined, { signal }).then((data) => parseStrict(llmProfilesSchema, data)),
    staleTime: STALE.reference,
  });
}

export function useAuthSessions(enabled = true) {
  return useQuery({
    queryKey: ["settings", "auth-sessions"], enabled,
    queryFn: ({ signal }) => api.get<unknown>("/auth/sessions", undefined, { signal }).then((data) => parseStrict(authSessionsSchema, data)),
    staleTime: STALE.analysis,
  });
}

export function useTestLlmProfile() {
  const qc = useQueryClient();
  const { run: runSingleFlight } = useSingleFlight();
  const mutation = useMutation({
    mutationFn: ({ profileId, timeoutSeconds }: { profileId: number; timeoutSeconds: number }) => {
      if (!Number.isInteger(timeoutSeconds) || timeoutSeconds < 5 || timeoutSeconds > 300) {
        return Promise.reject(new Error("Profile 超时必须为 5–300 秒整数"));
      }
      return api
        .post<unknown>(`/config/llm/profiles/${profileId}/test`, {}, undefined, { timeoutMs: timeoutSeconds * 1_000 + 5_000 })
        .then((data) => parseStrict(llmProfileTestResultSchema, data));
    },
    retry: false,
    onSuccess: (result) => {
      toast[result.ok ? "success" : "error"](result.ok ? "Profile 连通正常" : "Profile 连通测试未通过");
    },
    onError: (error) => {
      if (error instanceof TimeoutError) toast.error("Profile 连通测试超时");
      else if (error.name === "AbortError") toast.info("Profile 连通测试已取消");
      else toast.error("Profile 测试失败");
    },
    onSettled: () => { void qc.invalidateQueries({ queryKey: PROFILE_KEY, exact: true }); },
  });
  const mutateAsync = (variables: { profileId: number; timeoutSeconds: number }) => {
    return runSingleFlight(String(variables.profileId), () => mutation.mutateAsync(variables));
  };
  return {
    ...mutation,
    mutate: (variables: { profileId: number; timeoutSeconds: number }) => { void mutateAsync(variables).catch(() => undefined); },
    mutateAsync,
  };
}

type CreateSafeInput = Omit<LlmProfileCreateInput, "api_key">;
type UpdateSafeInput = Omit<LlmProfileUpdateInput, "api_key">;
type SecretWrite<T> = { body: T; secretId: number };
type ScopedCreateWrite = { scope: number; body: LlmProfileCreateInput };

/** 原始 key 只短暂存在闭包 Map；React Query variables 永远只存无密钥元数据。 */
export function useCreateLlmProfile() {
  const qc = useQueryClient();
  const secrets = useRef(new Map<number, string>());
  const sequence = useRef(0);
  const { run: runSingleFlight } = useSingleFlight();
  const mutation = useMutation({
    mutationFn: ({ body, secretId }: SecretWrite<CreateSafeInput> & { scope: number }) => {
      const apiKey = secrets.current.get(secretId) ?? "";
      secrets.current.delete(secretId);
      return api.post<unknown>("/config/llm/profiles", llmProfileCreateSchema.parse({ ...body, api_key: apiKey })).then((data) => parseStrict(llmProfileSchema, data));
    },
    retry: false,
    onSuccess: () => { toast.success("已新建 LLM Profile"); void qc.invalidateQueries({ queryKey: PROFILE_KEY, exact: true }); },
    onError: () => toast.error("新建 Profile 失败"),
  });
  const mutateAsync = ({ scope, body: input }: ScopedCreateWrite) => {
    return runSingleFlight(String(scope), () => {
      const { api_key: apiKey, ...body } = input;
      const secretId = ++sequence.current;
      secrets.current.set(secretId, apiKey);
      const request = mutation.mutateAsync({ scope, body, secretId });
      void request.finally(() => secrets.current.delete(secretId)).catch(() => undefined);
      return request;
    });
  };
  return {
    ...mutation,
    mutate: (input: ScopedCreateWrite) => { void mutateAsync(input).catch(() => undefined); },
    mutateAsync,
  };
}

export function useUpdateLlmProfile() {
  const qc = useQueryClient();
  const secrets = useRef(new Map<number, string>());
  const sequence = useRef(0);
  const { run: runSingleFlight } = useSingleFlight();
  const mutation = useMutation({
    mutationFn: ({ body, secretId }: SecretWrite<{ id: number; body: UpdateSafeInput }>) => {
      const apiKey = secrets.current.get(secretId);
      secrets.current.delete(secretId);
      const payload = llmProfileUpdateSchema.parse({ ...body.body, ...(apiKey ? { api_key: apiKey } : {}) });
      return api.put<unknown>(`/config/llm/profiles/${body.id}`, payload).then((data) => parseStrict(llmProfileSchema, data));
    },
    retry: false,
    onSuccess: () => { toast.success("Profile 已保存"); void qc.invalidateQueries({ queryKey: PROFILE_KEY, exact: true }); },
    onError: () => toast.error("保存 Profile 失败"),
  });
  const mutateAsync = ({ id, body: input }: { id: number; body: LlmProfileUpdateInput }) => {
    return runSingleFlight(String(id), () => {
      const { api_key: apiKey, ...body } = input;
      const secretId = ++sequence.current;
      if (apiKey) secrets.current.set(secretId, apiKey);
      const request = mutation.mutateAsync({ body: { id, body }, secretId });
      void request.finally(() => secrets.current.delete(secretId)).catch(() => undefined);
      return request;
    });
  };
  return {
    ...mutation,
    mutate: (input: { id: number; body: LlmProfileUpdateInput }) => { void mutateAsync(input).catch(() => undefined); },
    mutateAsync,
  };
}

export function useSetDefaultLlmProfile() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (id: number) => api.post<unknown>(`/config/llm/profiles/${id}/default`, {}).then((data) => parseStrict(llmProfileSchema, data)), retry: false,
    onSuccess: () => { toast.success("已设为默认 Profile"); void qc.invalidateQueries({ queryKey: PROFILE_KEY }); },
    onError: () => toast.error("设置默认 Profile 失败"),
  });
}

export function useDeleteLlmProfile() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: ({ id, name }: { id: number; name: string }) => api.del<unknown>(`/config/llm/profiles/${id}`, { confirm: true, confirm_text: name }).then((data) => parseStrict(llmProfileDeleteSchema, data)), retry: false,
    onSuccess: () => { toast.success("Profile 已删除"); void qc.invalidateQueries({ queryKey: PROFILE_KEY }); },
    onError: () => toast.error("删除 Profile 失败"),
  });
}
