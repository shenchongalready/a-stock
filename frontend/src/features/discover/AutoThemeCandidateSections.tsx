import { Badge } from "@/components/ui/Badge";
import { Button } from "@/components/ui/Button";
import { Dialog } from "@/components/ui/Dialog";
import { Num } from "@/components/ui/Num";
import type { Theme } from "@/api/schemas/discover";
import type { AutoThemeCandidateIntent } from "@/api/hooks/discover";

export type CandidateDialogAction = {
  candidate: Theme;
  intent: AutoThemeCandidateIntent;
};

function CandidateRow({
  candidate,
  onAction,
}: {
  candidate: Theme;
  onAction: (action: CandidateDialogAction) => void;
}) {
  return (
    <li className="flex flex-col gap-sp-3 py-sp-3 sm:flex-row sm:items-center">
      <div className="flex min-w-0 flex-1 flex-col gap-sp-1">
        <div className="flex flex-wrap items-center gap-sp-2">
          <span className="font-medium text-primary">{candidate.name ?? "—"}</span>
          <Badge tone="neutral">AUTO</Badge>
          {candidate.category ? <span className="text-xs text-meta">{candidate.category}</span> : null}
        </div>
        {candidate.description ? <p className="text-xs text-meta">{candidate.description}</p> : null}
        <div className="flex flex-wrap gap-sp-3 text-xs text-secondary">
          <span>成分 <Num value={candidate.member_count} kind="int" className="text-xs" /> 只</span>
          <span>平均涨跌 <Num value={candidate.avg_pct_chg} kind="pct" pctMode="percent" tone="auto" className="text-xs" /></span>
        </div>
      </div>
      <div className="flex shrink-0 gap-sp-2">
        <Button size="sm" onClick={() => onAction({ candidate, intent: "adopt" })}>收养</Button>
        <Button size="sm" onClick={() => onAction({ candidate, intent: "reject" })}>拒绝</Button>
      </div>
    </li>
  );
}

export function AutoThemeCandidateList({
  candidates,
  onAction,
}: {
  candidates: Theme[];
  onAction: (action: CandidateDialogAction) => void;
}) {
  return (
    <ul className="flex flex-col divide-y divide-hairline">
      {candidates.map((candidate) => (
        <CandidateRow key={String(candidate.id)} candidate={candidate} onAction={onAction} />
      ))}
    </ul>
  );
}

export function AutoThemeCandidatePager({
  offset,
  limit,
  total,
  onOffsetChange,
}: {
  offset: number;
  limit: number;
  total: number;
  onOffsetChange: (offset: number) => void;
}) {
  const start = total === 0 ? 0 : offset + 1;
  const end = Math.min(offset + limit, total);
  return (
    <div className="flex flex-wrap items-center justify-between gap-sp-2 border-t border-hairline pt-sp-3 text-xs text-meta">
      <span>显示 {start}–{end} / 共 {total} 个候选</span>
      <div className="flex gap-sp-2">
        <Button size="sm" disabled={offset === 0} onClick={() => onOffsetChange(Math.max(0, offset - limit))}>上一页</Button>
        <Button size="sm" disabled={offset + limit >= total} onClick={() => onOffsetChange(offset + limit)}>下一页</Button>
      </div>
    </div>
  );
}

export function AutoThemeCandidateDialog({
  action,
  pending,
  onClose,
  onConfirm,
}: {
  action?: CandidateDialogAction;
  pending: boolean;
  onClose: () => void;
  onConfirm: () => void;
}) {
  const adopt = action?.intent === "adopt";
  return (
    <Dialog
      open={action != null}
      onOpenChange={(open) => { if (!open) onClose(); }}
      title={adopt ? "收养候选主题" : "拒绝候选主题"}
      description={adopt
        ? `确认将「${action?.candidate.name ?? "该候选"}」收养为系统主题？`
        : `确认拒绝「${action?.candidate.name ?? "该候选"}」并归档？`}
      footer={(
        <>
          <Button size="sm" onClick={onClose}>取消</Button>
          <Button variant="primary" size="sm" disabled={pending} onClick={onConfirm}>
            {pending ? "提交中…" : adopt ? "确认收养" : "确认拒绝"}
          </Button>
        </>
      )}
    />
  );
}
