import { useEffect, useState } from "react";
import { Dialog } from "@/components/ui/Dialog";
import { Button } from "@/components/ui/Button";
import { Field, Input, Select, Textarea } from "@/components/ui/Input";
import {
  useCreateWatchlistGroup,
  useDeleteWatchlistGroup,
  useUpdateWatchlistGroup,
} from "@/api/hooks/discover";
import type { WatchlistGroup } from "@/api/schemas/discover";

type Draft = { name: string; description: string; kind: string; themeId: string; sortOrder: string };
const emptyDraft: Draft = { name: "", description: "", kind: "CUSTOM", themeId: "", sortOrder: "100" };

export function GroupEditorDialog({ group, open, onOpenChange }: { group?: WatchlistGroup; open: boolean; onOpenChange: (open: boolean) => void }) {
  const create = useCreateWatchlistGroup();
  const update = useUpdateWatchlistGroup();
  const [draft, setDraft] = useState(emptyDraft);
  const editing = group?.id != null;
  const pending = create.isPending || update.isPending;

  useEffect(() => {
    if (!open) return;
    setDraft({
      name: group?.name ?? "",
      description: group?.description ?? "",
      kind: group?.kind ?? "CUSTOM",
      themeId: group?.theme_id == null ? "" : String(group.theme_id),
      sortOrder: String(group?.sort_order ?? 100),
    });
  }, [group, open]);

  const submit = () => {
    const common = {
      name: draft.name.trim(),
      description: draft.description.trim() || null,
      kind: draft.kind,
      theme_id: draft.kind === "THEME" && draft.themeId ? Number(draft.themeId) : null,
      sort_order: Number(draft.sortOrder),
    };
    if (!common.name || !Number.isInteger(common.sort_order) || common.sort_order < 0) return;
    if (editing) update.mutate({ id: group.id, patch: common }, { onSuccess: () => onOpenChange(false) });
    else create.mutate({ ...common, status: "ACTIVE" }, { onSuccess: () => onOpenChange(false) });
  };

  return (
    <Dialog
      open={open}
      onOpenChange={onOpenChange}
      title={editing ? "编辑自选分组" : "新建自选分组"}
      description="这是写操作。确认后将保存该分组。"
      footer={
        <>
          <Button size="sm" onClick={() => onOpenChange(false)}>取消</Button>
          <Button variant="primary" size="sm" disabled={pending || !draft.name.trim()} onClick={submit}>
            {pending ? "提交中…" : editing ? "确认保存" : "确认创建"}
          </Button>
        </>
      }
    >
      <div className="flex flex-col gap-sp-3">
        <Field label="分组名称"><Input value={draft.name} onChange={(event) => setDraft((old) => ({ ...old, name: event.target.value }))} /></Field>
        <Field label="分组类型">
          <Select value={draft.kind} onChange={(event) => setDraft((old) => ({ ...old, kind: event.target.value }))}>
            <option value="CUSTOM">自建</option>
            <option value="THEME">主题</option>
          </Select>
        </Field>
        {draft.kind === "THEME" ? <Field label="主题 ID"><Input className="num" type="number" min={1} value={draft.themeId} onChange={(event) => setDraft((old) => ({ ...old, themeId: event.target.value }))} /></Field> : null}
        <Field label="说明(可空)"><Textarea rows={3} value={draft.description} onChange={(event) => setDraft((old) => ({ ...old, description: event.target.value }))} /></Field>
        <Field label="排序"><Input className="num" type="number" min={0} value={draft.sortOrder} onChange={(event) => setDraft((old) => ({ ...old, sortOrder: event.target.value }))} /></Field>
      </div>
    </Dialog>
  );
}

export function DeleteGroupDialog({ group, open, onOpenChange }: { group?: WatchlistGroup; open: boolean; onOpenChange: (open: boolean) => void }) {
  const remove = useDeleteWatchlistGroup();
  return (
    <Dialog
      open={open}
      onOpenChange={onOpenChange}
      title="删除自选分组"
      description={`确认删除「${group?.name ?? "该分组"}」？分组内股票不会从自选池删除。`}
      footer={
        <>
          <Button size="sm" onClick={() => onOpenChange(false)}>取消</Button>
          <Button variant="primary" size="sm" disabled={remove.isPending || group?.id == null} onClick={() => group?.id != null && remove.mutate(group.id, { onSuccess: () => onOpenChange(false) })}>
            {remove.isPending ? "删除中…" : "确认删除"}
          </Button>
        </>
      }
    />
  );
}
