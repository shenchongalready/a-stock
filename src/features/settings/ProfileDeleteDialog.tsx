import { useEffect, useState } from "react";
import { useDeleteLlmProfile } from "@/api/hooks/settings";
import type { LlmProfile } from "@/api/schemas/ops";
import { Button } from "@/components/ui/Button";
import { Dialog } from "@/components/ui/Dialog";
import { Field, Input } from "@/components/ui/Input";

export function ProfileDeleteDialog({ profile, open, onOpenChange }: { profile?: LlmProfile; open: boolean; onOpenChange: (open: boolean) => void }) {
  const [confirmText, setConfirmText] = useState("");
  const remove = useDeleteLlmProfile();
  useEffect(() => { if (open) setConfirmText(""); }, [open, profile]);
  const confirmed = profile != null && confirmText === profile.name;
  return (
    <Dialog
      open={open}
      onOpenChange={onOpenChange}
      title="删除 LLM Profile"
      description="删除后无法恢复；若删除默认项，服务端会选择另一启用项。"
      footer={(
        <>
          <Button size="sm" onClick={() => onOpenChange(false)}>取消</Button>
          <Button variant="primary" size="sm" disabled={!confirmed || remove.isPending} onClick={() => {
            if (!profile || !confirmed) return;
            remove.mutate({ id: profile.id, name: profile.name }, { onSuccess: () => onOpenChange(false) });
          }}>{remove.isPending ? "删除中…" : "确认删除"}</Button>
        </>
      )}
    >
      <Field label={<>请输入 Profile 名称 <span className="font-medium text-primary">{profile?.name}</span></>}>
        <Input value={confirmText} onChange={(event) => setConfirmText(event.target.value)} autoComplete="off" />
      </Field>
    </Dialog>
  );
}
