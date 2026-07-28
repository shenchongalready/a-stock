import { useNavigate } from "react-router-dom";
import { Card, SectionHeader, CardBody } from "@/components/data/Card";
import { DataBlock, EmptyState } from "@/components/ui/DataBlock";
import { SourceBadge } from "@/components/data/SourceBadge";
import { useQuotes } from "@/api/quote-center";
import { useWatchlist, useUpdateWatchlistEntry } from "@/api/hooks/watchlist";
import type { WatchlistRow } from "@/api/schemas/watchlist";
import { POOL_STAGES, groupPoolRows } from "./pool";
import { PoolSectionView, type PoolSectionViewProps } from "./PoolSectionView";

/**
 * FE-2 候选池区块(发现页下半区通栏密表·D-7,与全站盯盘密表同密度):
 * 三组段(CANDIDATE/VERIFYING/VERIFIED,LifecycleBadge+计数)——发现的终点容器,发现页自闭环(F-3)。
 * 报价走 QuoteCenter(禁独立轮询);stage 只读(服务端驱动·K-2),CRUD 仅归档+改 note(K-1)。
 */
export function CandidatePool() {
  const navigate = useNavigate();
  const q = useWatchlist();
  const update = useUpdateWatchlistEntry();
  const codes = (q.data ?? []).map((r) => r.ts_code);
  const quotes = useQuotes(codes);

  return (
    <Card>
      <SectionHeader
        title="候选池"
        meta={<SourceBadge label="候选池" endpoint="/watchlist?stage=" />}
      />
      <CardBody className="py-sp-1">
        <DataBlock
          query={q}
          isEmpty={(d) => groupPoolRowsTotal(d) === 0}
          empty={<EmptyState kind="onboarding" title="暂无候选" description="去智能选股 / 事件链 / 主题赛道一键入池,发现自此有落地" />}
        >
          {(rows) => {
            const groups = groupPoolRows(rows);
            return (
              <div className="flex flex-col gap-sp-3">
                {POOL_STAGES.map((stage) =>
                  groups[stage].length > 0 ? (
                    <PoolSection
                      key={stage}
                      stage={stage}
                      rows={groups[stage]}
                      quotes={quotes}
                      busy={update.isPending}
                      onGo={(code) => navigate(`/s/${code}`)}
                      onArchive={(id) => update.mutate({ id, archive: true })}
                      onNote={(id, note) => update.mutate({ id, note })}
                    />
                  ) : null,
                )}
              </div>
            );
          }}
        </DataBlock>
      </CardBody>
    </Card>
  );
}

function groupPoolRowsTotal(rows: WatchlistRow[]): number {
  const g = groupPoolRows(rows);
  return g.CANDIDATE.length + g.VERIFYING.length + g.VERIFIED.length;
}

/** 单 stage 段:LifecycleBadge + 计数 + 密表(展示层,story 可渲)。 */
export function PoolSection(props: PoolSectionViewProps) {
  return <PoolSectionView {...props} />;
}
