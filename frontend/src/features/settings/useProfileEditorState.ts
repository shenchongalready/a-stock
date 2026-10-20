import {
  useEffect,
  useRef,
  useState,
  type Dispatch,
  type MutableRefObject,
  type RefObject,
  type SetStateAction,
} from "react";
import { useCreateLlmProfile, useUpdateLlmProfile } from "@/api/hooks/settings";
import type { LlmProfile, LlmProviderRegistry } from "@/api/schemas/ops";
import { useOwnedAsyncAction } from "@/lib/useOwnedAsyncAction";
import {
  buildProfileWrite,
  draftForProfile,
  withOfficialProvider,
  type ProfileDraft,
} from "./settingsModel";

interface ProfileSubmitContext {
  profile?: LlmProfile;
  draft: ProfileDraft;
  editing: boolean;
  generation: number;
  apiKeyRef: RefObject<HTMLInputElement>;
  activeGenerationRef: MutableRefObject<number>;
  create: ReturnType<typeof useCreateLlmProfile>;
  update: ReturnType<typeof useUpdateLlmProfile>;
  action: ReturnType<typeof useOwnedAsyncAction>;
  setFormError: Dispatch<SetStateAction<string | undefined>>;
  onOpenChange: (open: boolean) => void;
}

function buildProfileSubmit(context: ProfileSubmitContext) {
  return () => {
    const {
      profile,
      draft,
      editing,
      generation,
      apiKeyRef,
      activeGenerationRef,
      create,
      update,
      action,
      setFormError,
      onOpenChange,
    } = context;
    setFormError(undefined);
    const built = buildProfileWrite(
      draft,
      apiKeyRef.current?.value ?? "",
      editing,
    );
    if (!built.ok) {
      setFormError(built.message);
      return;
    }
    const requestGeneration = generation;
    const secretInput = apiKeyRef.current;
    const clearCurrentSecret = () => {
      if (
        activeGenerationRef.current === requestGeneration &&
        apiKeyRef.current === secretInput &&
        secretInput
      )
        secretInput.value = "";
    };
    void action.run(
      () => profile
        ? update.mutateAsync({ id: profile.id, body: built.data })
        : create.mutateAsync({
            scope: requestGeneration,
            body: built.data as Parameters<typeof create.mutateAsync>[0]["body"],
          }),
      { onSuccess: () => {
        clearCurrentSecret();
        onOpenChange(false);
      }, onError: () => {
        clearCurrentSecret();
        setFormError("保存失败，请核对配置后重试");
      } },
    );
  };
}

function profileModelOptions(
  draft: ProfileDraft,
  registry: LlmProviderRegistry,
) {
  const provider =
    draft.provider_kind === "OFFICIAL" ? registry[draft.provider] : undefined;
  const modelOptions = provider?.models ?? [];
  const legacyModel =
    draft.model && !modelOptions.includes(draft.model)
      ? draft.model
      : undefined;
  return { modelOptions, legacyModel };
}

export function useProfileEditorState({
  profile,
  registry,
  open,
  generation,
  onOpenChange,
}: {
  profile?: LlmProfile;
  registry: LlmProviderRegistry;
  open: boolean;
  generation: number;
  onOpenChange: (open: boolean) => void;
}) {
  const [draft, setDraft] = useState<ProfileDraft>(() =>
    draftForProfile(profile, registry),
  );
  const [formError, setFormError] = useState<string>();
  const apiKeyRef = useRef<HTMLInputElement>(null);
  const activeGenerationRef = useRef(generation);
  activeGenerationRef.current = generation;
  const create = useCreateLlmProfile();
  const update = useUpdateLlmProfile();
  const editing = profile != null;
  const action = useOwnedAsyncAction({ scope: profile ? `profile:${profile.id}` : "create", generation });
  const { modelOptions, legacyModel } = profileModelOptions(draft, registry);

  useEffect(() => {
    if (!open) return;
    setDraft(draftForProfile(profile, registry));
    setFormError(undefined);
    if (apiKeyRef.current) apiKeyRef.current.value = "";
  }, [generation, open, profile, registry]);

  const changeKind = (providerKind: ProfileDraft["provider_kind"]) => {
    if (providerKind === "OFFICIAL") {
      const provider = Object.keys(registry)[0] ?? "";
      setDraft((old) => ({
        ...withOfficialProvider(old, provider, registry),
        provider_kind: "OFFICIAL",
      }));
      return;
    }
    setDraft((old) => ({
      ...old,
      provider_kind: "CUSTOM",
      provider: "CUSTOM",
      base_url: "",
      model: "",
    }));
  };

  const submit = buildProfileSubmit({
    profile,
    draft,
    editing,
    generation,
    apiKeyRef,
    activeGenerationRef,
    create,
    update,
    action,
    setFormError,
    onOpenChange,
  });

  return {
    draft,
    setDraft,
    formError,
    apiKeyRef,
    editing,
    pending: action.pending,
    modelOptions,
    legacyModel,
    changeKind,
    submit,
  };
}
