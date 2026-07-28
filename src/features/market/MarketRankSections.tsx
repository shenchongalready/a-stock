import type { NavigateFunction } from "react-router-dom";
import { Card, SectionHeader, CardBody } from "@/components/data/Card";
import { DataBlock, EmptyState } from "@/components/ui/DataBlock";
import { Num } from "@/components/ui/Num";
import { SourceBadge } from "@/components/data/SourceBadge";
import { FreshnessBadge } from "@/components/data/FreshnessBadge";
import { useHotConcepts } from "@/api/hooks/market";
import { useDragonTiger } from "@/api/hooks/symbol";

export function ConceptSpreadCard({
  query,
}: {
  query: ReturnType<typeof useHotConcepts>;
}) {
  return (
    <Card>
      <SectionHeader
        title="概念扩散"
        meta={
          <span className="flex items-center gap-sp-2">
            <SourceBadge label="概念热度" endpoint="/hot/concepts" />
            <FreshnessBadge at={query.data?.fetched_at} />
          </span>
        }
      />
      <CardBody className="py-sp-1">
        <DataBlock
          query={query}
          isEmpty={(data) => data.items.length === 0}
          empty={<EmptyState title="暂无概念数据" />}
          errorMessage="概念读取失败"
        >
          {(data) => (
            <ul className="flex max-h-[240px] flex-col divide-y divide-hairline overflow-y-auto">
              {data.items.map((row, index) => {
                const leader = row.stocks[0];
                return (
                  <li
                    key={`${row.code ?? row.concept ?? "c"}-${index}`}
                    className="flex items-center gap-sp-3 py-sp-2"
                  >
                    <span className="flex min-w-0 flex-1 flex-col">
                      <span className="truncate text-sm text-primary">
                        {row.concept ?? row.code ?? "—"}
                      </span>
                      <span className="truncate text-[11px] text-meta">
                        {leader?.name ? `领涨 ${leader.name}` : "—"}
                        {row.count != null ? ` · ${row.count} 只` : ""}
                      </span>
                    </span>
                    <span className="flex shrink-0 flex-col items-end">
                      <Num
                        value={leader?.pct_chg ?? null}
                        kind="pct"
                        pctMode="percent"
                        tone="auto"
                        className="text-sm"
                      />
                      <span className="text-[10px] text-meta">龙头</span>
                    </span>
                  </li>
                );
              })}
            </ul>
          )}
        </DataBlock>
      </CardBody>
    </Card>
  );
}

export function DragonTigerCard({
  query,
  navigate,
}: {
  query: ReturnType<typeof useDragonTiger>;
  navigate: NavigateFunction;
}) {
  return (
    <Card>
      <SectionHeader
        title="龙虎榜"
        meta={<SourceBadge label="龙虎榜" endpoint="/market/dragon-tiger" />}
      />
      <CardBody className="py-sp-1">
        <DataBlock
          query={query}
          isEmpty={(rows) => rows.length === 0}
          empty={<EmptyState title="暂无龙虎榜数据" />}
          errorMessage="龙虎榜读取失败"
        >
          {(rows) => (
            <ul className="flex max-h-[280px] flex-col gap-sp-2 overflow-y-auto">
              {rows.map((row, index) => (
                <li key={`${row.ts_code ?? "dt"}-${index}`}>
                  <button
                    type="button"
                    disabled={!row.ts_code}
                    onClick={() => row.ts_code && navigate(`/s/${row.ts_code}`)}
                    className="flex w-full flex-col gap-sp-1 rounded-card border border-line bg-card p-sp-3 text-left transition-colors hover:bg-sunken disabled:cursor-default"
                  >
                    <div className="flex items-center gap-sp-2">
                      <span className="truncate font-medium text-primary">
                        {row.name ?? row.ts_code ?? "—"}
                      </span>
                      <Num
                        value={row.ts_code ?? null}
                        kind="code"
                        className="text-[10px] text-meta"
                      />
                      <Num
                        value={row.net_buy_amt ?? null}
                        kind="large"
                        tone="auto"
                        className="ml-auto text-sm"
                      />
                    </div>
                    {row.reason ? (
                      <span className="truncate text-[11px] text-meta">
                        {row.reason}
                      </span>
                    ) : null}
                  </button>
                </li>
              ))}
            </ul>
          )}
        </DataBlock>
      </CardBody>
    </Card>
  );
}
