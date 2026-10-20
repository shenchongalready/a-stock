import type { Dispatch, RefObject, SetStateAction } from "react";
import { Field, Input, Select } from "@/components/ui/Input";
import type { LlmProfile, LlmProviderRegistry } from "@/api/schemas/ops";
import { withOfficialProvider, type ProfileDraft } from "./settingsModel";

interface ProfileFieldsProps {
  profile?: LlmProfile;
  registry: LlmProviderRegistry;
  draft: ProfileDraft;
  setDraft: Dispatch<SetStateAction<ProfileDraft>>;
  apiKeyRef: RefObject<HTMLInputElement>;
  modelOptions: string[];
  legacyModel?: string;
  onKindChange: (kind: ProfileDraft["provider_kind"]) => void;
}

function ProfileIdentityFields({
  draft,
  setDraft,
  onKindChange,
}: ProfileFieldsProps) {
  return (
    <>
      <Field label="名称">
        <Input
          value={draft.name}
          onChange={(event) =>
            setDraft((old) => ({ ...old, name: event.target.value }))
          }
        />
      </Field>
      <Field label="Provider 类型">
        <Select
          value={draft.provider_kind}
          onChange={(event) =>
            onKindChange(event.target.value as ProfileDraft["provider_kind"])
          }
        >
          <option value="OFFICIAL">官方</option>
          <option value="CUSTOM">自定义</option>
        </Select>
      </Field>
    </>
  );
}

function OfficialProviderFields({
  registry,
  draft,
  setDraft,
  legacyModel,
  modelOptions,
}: ProfileFieldsProps) {
  return (
    <>
      <Field label="Provider">
        <Select
          value={draft.provider}
          onChange={(event) =>
            setDraft((old) =>
              withOfficialProvider(old, event.target.value, registry),
            )
          }
        >
          {!registry[draft.provider] && draft.provider ? (
            <option value={draft.provider}>
              {draft.provider}（现有目录外 Provider）
            </option>
          ) : null}
          {Object.entries(registry).map(([key, meta]) => (
            <option key={key} value={key}>
              {meta.label}
            </option>
          ))}
        </Select>
      </Field>
      <Field label="模型">
        <Select
          value={draft.model}
          onChange={(event) =>
            setDraft((old) => ({ ...old, model: event.target.value }))
          }
        >
          {legacyModel ? (
            <option value={legacyModel}>{legacyModel}（现有目录外模型）</option>
          ) : null}
          {modelOptions.map((model) => (
            <option key={model} value={model}>
              {model}
            </option>
          ))}
        </Select>
      </Field>
    </>
  );
}

function CustomProviderFields({ draft, setDraft }: ProfileFieldsProps) {
  return (
    <>
      <Field label="Provider 标识">
        <Input
          value={draft.provider}
          onChange={(event) =>
            setDraft((old) => ({ ...old, provider: event.target.value }))
          }
        />
      </Field>
      <Field label="模型">
        <Input
          value={draft.model}
          onChange={(event) =>
            setDraft((old) => ({ ...old, model: event.target.value }))
          }
        />
      </Field>
      <Field label="Base URL" className="sm:col-span-2">
        <Input
          type="url"
          value={draft.base_url}
          onChange={(event) =>
            setDraft((old) => ({ ...old, base_url: event.target.value }))
          }
        />
      </Field>
    </>
  );
}

function ProfileRuntimeFields({
  profile,
  draft,
  setDraft,
  apiKeyRef,
}: ProfileFieldsProps) {
  const editing = profile != null;
  return (
    <>
      <Field
        label={
          editing
            ? `API Key（留空保留 ${profile.api_key_mask ?? "现有密钥"}）`
            : "API Key（必填）"
        }
        className="sm:col-span-2"
      >
        <Input
          ref={apiKeyRef}
          type="password"
          autoComplete="new-password"
          placeholder={editing ? "留空即不更新" : "输入 API Key"}
        />
      </Field>
      <Field label="超时（秒）">
        <Input
          type="number"
          min={5}
          max={300}
          value={draft.timeout_seconds}
          onChange={(event) =>
            setDraft((old) => ({
              ...old,
              timeout_seconds: Number(event.target.value),
            }))
          }
        />
      </Field>
      <Field label="最大重试">
        <Input
          type="number"
          min={0}
          max={5}
          value={draft.max_retries}
          onChange={(event) =>
            setDraft((old) => ({
              ...old,
              max_retries: Number(event.target.value),
            }))
          }
        />
      </Field>
      <label className="flex items-center gap-sp-2 text-xs text-secondary">
        <input
          type="checkbox"
          checked={draft.enabled}
          onChange={(event) =>
            setDraft((old) => ({ ...old, enabled: event.target.checked }))
          }
        />
        启用
      </label>
      <label className="flex items-center gap-sp-2 text-xs text-secondary">
        <input
          type="checkbox"
          checked={draft.is_default}
          onChange={(event) =>
            setDraft((old) => ({ ...old, is_default: event.target.checked }))
          }
        />
        设为默认
      </label>
    </>
  );
}

export function ProfileEditorFields(props: ProfileFieldsProps) {
  return (
    <div className="grid grid-cols-1 gap-sp-3 sm:grid-cols-2">
      <ProfileIdentityFields {...props} />
      {props.draft.provider_kind === "OFFICIAL" ? (
        <OfficialProviderFields {...props} />
      ) : (
        <CustomProviderFields {...props} />
      )}
      <ProfileRuntimeFields {...props} />
    </div>
  );
}
