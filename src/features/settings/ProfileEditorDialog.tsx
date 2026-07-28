import { Dialog } from "@/components/ui/Dialog";
import { Button } from "@/components/ui/Button";
import type { LlmProfile, LlmProviderRegistry } from "@/api/schemas/ops";
import { ProfileEditorFields } from "./ProfileEditorFields";
import { useProfileEditorState } from "./useProfileEditorState";

export function ProfileEditorDialog({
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
  const editor = useProfileEditorState({ profile, registry, open, generation, onOpenChange });

  return (
    <Dialog
      open={open}
      onOpenChange={onOpenChange}
      title={editor.editing ? `编辑 Profile · ${profile!.name}` : "新建 LLM Profile"}
      description="配置仅属于当前账户；API Key 只提交、不回显。"
      className="max-w-2xl"
      footer={(
        <>
          <Button size="sm" onClick={() => onOpenChange(false)}>取消</Button>
          <Button variant="primary" size="sm" disabled={editor.pending} onClick={editor.submit}>{editor.pending ? "保存中…" : "确认保存"}</Button>
        </>
      )}
    >
      <ProfileEditorFields profile={profile} registry={registry} draft={editor.draft} setDraft={editor.setDraft} apiKeyRef={editor.apiKeyRef} modelOptions={editor.modelOptions} legacyModel={editor.legacyModel} onKindChange={editor.changeKind} />
      {editor.formError ? <p role="alert" className="mt-sp-3 rounded-chip bg-error-surface px-sp-3 py-sp-2 text-xs text-bull-text">{editor.formError}</p> : null}
    </Dialog>
  );
}
