import { useEffect, useState } from "react";
import { useAutoThemeCandidateAction, useAutoThemeCandidates } from "@/api/hooks/discover";
import { SourceBadge } from "@/components/data/SourceBadge";
import { SectionHeader, CardBody } from "@/components/data/Card";
import { DataBlock, EmptyState } from "@/components/ui/DataBlock";
import {
  AutoThemeCandidateDialog,
  AutoThemeCandidateList,
  AutoThemeCandidatePager,
  type CandidateDialogAction,
} from "./AutoThemeCandidateSections";

export function normalizedCandidateOffset(total: number, limit: number) {
  if (total === 0) return 0;
  return Math.floor((total - 1) / limit) * limit;
}

export function AutoThemeCandidates() {
  const [offset, setOffset] = useState(0);
  const [action, setAction] = useState<CandidateDialogAction>();
  const query = useAutoThemeCandidates(true, offset);
  const mutation = useAutoThemeCandidateAction();

  useEffect(() => {
    if (!query.data || offset < query.data.total) return;
    const next = normalizedCandidateOffset(query.data.total, query.data.limit);
    if (next !== offset) setOffset(next);
  }, [offset, query.data]);

  const confirmAction = () => {
    if (!action) return;
    const submitted = action;
    void mutation.mutateAsync({ id: action.candidate.id, intent: action.intent })
      .then(() => setAction((current) => current === submitted ? undefined : current))
      .catch(() => undefined);
  };
  const pending = action ? mutation.pendingIds.has(String(action.candidate.id)) : false;

  return (
    <section className="border-t border-hairline" aria-label="待收养候选">
      <SectionHeader title="待收养候选" meta={<SourceBadge label="AUTO 主题候选" endpoint="/admin/themes/auto-candidates" />} />
      <CardBody className="py-sp-1">
        <DataBlock query={query} isEmpty={(page) => page.rows.length === 0} empty={<EmptyState title="暂无待收养候选" />} errorMessage="候选主题读取失败">
          {(page) => (
            <>
              <AutoThemeCandidateList candidates={page.rows} onAction={setAction} />
              <AutoThemeCandidatePager offset={page.offset} limit={page.limit} total={page.total} onOffsetChange={setOffset} />
            </>
          )}
        </DataBlock>
      </CardBody>
      <AutoThemeCandidateDialog action={action} pending={pending} onClose={() => setAction(undefined)} onConfirm={confirmAction} />
    </section>
  );
}
