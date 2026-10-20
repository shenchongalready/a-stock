import { useEffect, useState } from "react";
import { Dialog } from "@/components/ui/Dialog";
import { Button } from "@/components/ui/Button";
import { Field, Input, Textarea } from "@/components/ui/Input";
import { DataBlock, EmptyState } from "@/components/ui/DataBlock";
import {
  useAddThemeMember,
  useCreateTheme,
  useRemoveThemeMember,
  useThemeMembers,
  useUpdateTheme,
} from "@/api/hooks/discover";
import type { Theme } from "@/api/schemas/discover";

type ThemeDraft = {
  name: string;
  category: string;
  description: string;
  sortOrder: string;
};

const emptyDraft: ThemeDraft = { name: "", category: "", description: "", sortOrder: "100" };

export function ThemeEditorDialog({ theme, open, onOpenChange }: { theme?: Theme; open: boolean; onOpenChange: (open: boolean) => void }) {
  const create = useCreateTheme();
  const update = useUpdateTheme();
  const [draft, setDraft] = useState(emptyDraft);
  const editing = theme?.id != null;
  const pending = create.isPending || update.isPending;

  useEffect(() => {
    if (!open) return;
    setDraft({
      name: theme?.name ?? "",
      category: theme?.category ?? "",
      description: theme?.description ?? "",
      sortOrder: String(theme?.sort_order ?? 100),
    });
  }, [open, theme]);

  const submit = () => {
    const common = {
      name: draft.name.trim(),
      category: draft.category.trim() || null,
      description: draft.description.trim() || null,
      parent_id: null,
      sort_order: Number(draft.sortOrder),
    };
    if (!common.name || !Number.isInteger(common.sort_order) || common.sort_order < 0) return;
    if (editing) {
      update.mutate({ id: theme.id, patch: common }, { onSuccess: () => onOpenChange(false) });
    } else {
      create.mutate({ ...common, kind: "USER", status: "ACTIVE" }, { onSuccess: () => onOpenChange(false) });
    }
  };

  return (
    <Dialog
      open={open}
      onOpenChange={onOpenChange}
      title={editing ? "编辑自建主题" : "新建自建主题"}
      description="这是写操作。确认后将保存主题名称、分类和说明。"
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
        <Field label="主题名称"><Input value={draft.name} onChange={(event) => setDraft((old) => ({ ...old, name: event.target.value }))} /></Field>
        <Field label="分类(可空)"><Input value={draft.category} onChange={(event) => setDraft((old) => ({ ...old, category: event.target.value }))} /></Field>
        <Field label="主题说明(可空)"><Textarea rows={3} value={draft.description} onChange={(event) => setDraft((old) => ({ ...old, description: event.target.value }))} /></Field>
        <Field label="排序"><Input className="num" type="number" min={0} value={draft.sortOrder} onChange={(event) => setDraft((old) => ({ ...old, sortOrder: event.target.value }))} /></Field>
      </div>
    </Dialog>
  );
}
export function ThemeMembersDialog({ theme, open, onOpenChange }: { theme?: Theme; open: boolean; onOpenChange: (open: boolean) => void }) {
  const q = useThemeMembers(open ? theme?.id : undefined);
  const add = useAddThemeMember(theme?.id);
  const remove = useRemoveThemeMember(theme?.id);
  const [code, setCode] = useState("");
  const [name, setName] = useState("");
  const [removingCode, setRemovingCode] = useState<string>();

  const addMember = () => {
    const tsCode = code.trim().toUpperCase();
    if (!tsCode) return;
    add.mutate(
      { ts_code: tsCode, stock_name: name.trim() || null, weight: null, source: "MANUAL", note: null },
      { onSuccess: () => { setCode(""); setName(""); } },
    );
  };

  return (
    <>
      <Dialog
        open={open}
        onOpenChange={onOpenChange}
        title={`管理成分 · ${theme?.name ?? "主题"}`}
        description="添加和移除都会写入主题成员；每次操作均需在弹窗中明确确认。"
        footer={<Button size="sm" onClick={() => onOpenChange(false)}>关闭</Button>}
      >
        <div className="flex flex-col gap-sp-3">
          <div className="grid grid-cols-[1fr_1fr_auto] gap-sp-2">
            <Input uiSize="sm" className="num uppercase" placeholder="600519.SH" value={code} onChange={(event) => setCode(event.target.value)} />
            <Input uiSize="sm" placeholder="名称(可空)" value={name} onChange={(event) => setName(event.target.value)} />
            <Button variant="primary" size="sm" disabled={add.isPending || !code.trim()} onClick={addMember}>确认添加</Button>
          </div>
          <DataBlock query={q} isEmpty={(rows) => rows.length === 0} empty={<EmptyState title="暂无主题成分" />} errorMessage="主题成分读取失败">
            {(rows) => (
              <ul className="max-h-64 divide-y divide-hairline overflow-y-auto">
                {rows.map((member, index) => (
                  <li key={`${member.ts_code ?? index}`} className="flex items-center gap-sp-2 py-sp-2 text-xs">
                    <span className="num text-primary">{member.ts_code ?? "—"}</span>
                    <span className="min-w-0 flex-1 truncate text-secondary">{member.stock_name ?? "—"}</span>
                    <Button size="sm" disabled={remove.isPending} onClick={() => member.ts_code && setRemovingCode(member.ts_code)}>移除</Button>
                  </li>
                ))}
              </ul>
            )}
          </DataBlock>
        </div>
      </Dialog>
      <Dialog
        open={removingCode != null}
        onOpenChange={(next) => { if (!next) setRemovingCode(undefined); }}
        title="移除主题成分"
        description={`确认从「${theme?.name ?? "该主题"}」移除 ${removingCode ?? "该标的"}？`}
        footer={
          <>
            <Button size="sm" onClick={() => setRemovingCode(undefined)}>取消</Button>
            <Button variant="primary" size="sm" disabled={remove.isPending || !removingCode} onClick={() => removingCode && remove.mutate(removingCode, { onSuccess: () => setRemovingCode(undefined) })}>
              {remove.isPending ? "移除中…" : "确认移除"}
            </Button>
          </>
        }
      />
    </>
  );
}
