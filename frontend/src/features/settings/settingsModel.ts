import {
  llmProfileCreateSchema,
  llmProfileUpdateSchema,
  type LlmProfile,
  type LlmProfileCreateInput,
  type LlmProfileUpdateInput,
  type LlmProviderRegistry,
} from "@/api/schemas/ops";

export type ProfileDraft = {
  name: string;
  provider: string;
  provider_kind: "OFFICIAL" | "CUSTOM";
  base_url: string;
  model: string;
  enabled: boolean;
  is_default: boolean;
  timeout_seconds: number;
  max_retries: number;
};

export function draftForProfile(profile: LlmProfile | undefined, registry: LlmProviderRegistry): ProfileDraft {
  if (profile) {
    return {
      name: profile.name,
      provider: profile.provider,
      provider_kind: profile.provider_kind,
      base_url: profile.base_url,
      model: profile.model,
      enabled: profile.enabled,
      is_default: profile.is_default,
      timeout_seconds: profile.timeout_seconds,
      max_retries: profile.max_retries,
    };
  }
  const provider = Object.keys(registry)[0] ?? "";
  const meta = registry[provider];
  return {
    name: "",
    provider,
    provider_kind: "OFFICIAL",
    base_url: meta?.base_url ?? "",
    model: meta?.default_model ?? "",
    enabled: true,
    is_default: false,
    timeout_seconds: 60,
    max_retries: 2,
  };
}

export function withOfficialProvider(draft: ProfileDraft, provider: string, registry: LlmProviderRegistry): ProfileDraft {
  const meta = registry[provider];
  return { ...draft, provider, base_url: meta?.base_url ?? "", model: meta?.default_model ?? "" };
}

type BuildResult =
  | { ok: true; data: LlmProfileCreateInput | LlmProfileUpdateInput }
  | { ok: false; message: string };

/** API key 只从密码 input 的瞬时值进入请求对象，不进入 React draft/cache。 */
export function buildProfileWrite(draft: ProfileDraft, apiKey: string, editing: boolean): BuildResult {
  const common = {
    name: draft.name.trim(),
    provider: draft.provider.trim(),
    provider_kind: draft.provider_kind,
    ...(draft.provider_kind === "CUSTOM" ? { base_url: draft.base_url.trim() } : {}),
    model: draft.model.trim(),
    enabled: draft.enabled,
    is_default: draft.is_default,
    timeout_seconds: draft.timeout_seconds,
    max_retries: draft.max_retries,
    confirm: true as const,
  };
  const parsed = editing
    ? llmProfileUpdateSchema.safeParse({ ...common, ...(apiKey.trim() ? { api_key: apiKey.trim() } : {}) })
    : llmProfileCreateSchema.safeParse({ ...common, api_key: apiKey.trim() });
  if (!parsed.success) return { ok: false, message: parsed.error.issues[0]?.message ?? "请检查配置" };
  return { ok: true, data: parsed.data };
}
