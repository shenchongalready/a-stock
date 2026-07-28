import { Pencil, Trash2, Users } from "lucide-react";
import { Badge } from "@/components/ui/Badge";
import { Button } from "@/components/ui/Button";
import { Dialog } from "@/components/ui/Dialog";
import { Num } from "@/components/ui/Num";
import type { Theme } from "@/api/schemas/discover";

export type ThemeAction = { kind: "delete" | "pool"; theme: Theme };

interface ThemeRowProps {
  theme: Theme;
  onMembers: (theme: Theme) => void;
  onAction: (action: ThemeAction) => void;
  onEdit: (theme: Theme) => void;
}

function ThemeActions({
  theme,
  editable,
  onMembers,
  onAction,
  onEdit,
}: ThemeRowProps & { editable: boolean }) {
  if (theme.id == null) return null;
  return (
    <span className="flex shrink-0 items-center gap-sp-1">
      {editable ? (
        <Button variant="secondary" size="sm" onClick={() => onMembers(theme)}>
          <Users size={13} aria-hidden /> 成分
        </Button>
      ) : null}
      <Button
        variant="secondary"
        size="sm"
        onClick={() => onAction({ kind: "pool", theme })}
      >
        成分入池
      </Button>
      {editable ? (
        <Button
          variant="secondary"
          size="sm"
          aria-label={`编辑 ${theme.name ?? "主题"}`}
          onClick={() => onEdit(theme)}
        >
          <Pencil size={13} aria-hidden />
        </Button>
      ) : null}
      {editable ? (
        <Button
          variant="secondary"
          size="sm"
          aria-label={`删除 ${theme.name ?? "主题"}`}
          onClick={() => onAction({ kind: "delete", theme })}
        >
          <Trash2 size={13} aria-hidden />
        </Button>
      ) : null}
    </span>
  );
}

function ThemeRow(props: ThemeRowProps) {
  const { theme } = props;
  const editable = /自建|custom|user/i.test(theme.kind ?? "");
  const kindLabel = editable
    ? "自建"
    : /system|系统/i.test(theme.kind ?? "")
      ? "系统"
      : (theme.category ?? theme.kind ?? "系统");
  return (
    <li className="flex items-center gap-sp-3 py-sp-3">
      <div className="flex min-w-0 flex-1 flex-col gap-sp-1">
        <div className="flex items-center gap-sp-2">
          <span className="truncate font-medium text-primary">
            {theme.name ?? "—"}
          </span>
          <Badge tone={editable ? "brand" : "neutral"}>{kindLabel}</Badge>
          {theme.member_count != null ? (
            <span className="text-[11px] text-meta">
              <Num
                value={theme.member_count}
                kind="int"
                className="text-[11px]"
              />{" "}
              只
            </span>
          ) : null}
        </div>
        {theme.description ? (
          <span className="truncate text-[11px] text-meta">
            {theme.description}
          </span>
        ) : null}
      </div>
      {theme.avg_pct_chg != null ? (
        <Num
          value={theme.avg_pct_chg}
          kind="pct"
          pctMode="percent"
          tone="auto"
          className="shrink-0 text-sm"
        />
      ) : null}
      <ThemeActions {...props} editable={editable} />
    </li>
  );
}

export function ThemeList({
  themes,
  onMembers,
  onAction,
  onEdit,
}: {
  themes: Theme[];
  onMembers: (theme: Theme) => void;
  onAction: (action: ThemeAction) => void;
  onEdit: (theme: Theme) => void;
}) {
  return (
    <ul className="flex flex-col divide-y divide-hairline">
      {themes.map((theme) => (
        <ThemeRow
          key={String(theme.id)}
          theme={theme}
          onMembers={onMembers}
          onAction={onAction}
          onEdit={onEdit}
        />
      ))}
    </ul>
  );
}

export function ThemeActionDialog({
  action,
  pending,
  onClose,
  onConfirm,
}: {
  action?: ThemeAction;
  pending: boolean;
  onClose: () => void;
  onConfirm: () => void;
}) {
  return (
    <Dialog
      open={action != null}
      onOpenChange={(open) => {
        if (!open) onClose();
      }}
      title={
        action?.kind === "delete"
          ? "删除主题"
          : "主题成分入池"
      }
      description={
        action?.kind === "delete"
          ? `确认删除「${action.theme.name ?? "该主题"}」？`
          : `确认将「${action?.theme.name ?? "该主题"}」的全部成分加入自选池？已存在标的会由后端幂等跳过。`
      }
      footer={
        <>
          <Button size="sm" onClick={onClose}>
            取消
          </Button>
          <Button
            variant="primary"
            size="sm"
            disabled={pending}
            onClick={onConfirm}
          >
            {pending ? "提交中…" : "确认执行"}
          </Button>
        </>
      }
    />
  );
}
