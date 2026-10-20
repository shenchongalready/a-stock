import { useNavigate } from "react-router-dom";
import { Card, SectionHeader, CardBody } from "@/components/data/Card";
import { DataBlock, EmptyState } from "@/components/ui/DataBlock";
import { DataTable, type Column } from "@/components/data/DataTable";
import { Num } from "@/components/ui/Num";
import { Badge } from "@/components/ui/Badge";
import { SourceBadge } from "@/components/data/SourceBadge";
import { FreshnessBadge } from "@/components/data/FreshnessBadge";
import { useHotStocks } from "@/api/hooks/market";
import type { HotStock } from "@/api/schemas/market";

/**
 * 热度榜卡(/hot/stocks,行→个股)。市场页 mkRank 与个股着陆页共用,**禁复制**。
 * 真后端无 price 字段(去现价列)；envelope 的 fetched_at 作为榜单新鲜度锚点。
 */
export function HotStocksCard({ limit = 50, maxHeight = 520 }: { limit?: number; maxHeight?: number }) {
  const nav = useNavigate();
  const hot = useHotStocks({ limit });
  const cols: Column<HotStock>[] = [
    { key: "order", header: "#", width: "40px", render: (r) => <span className="text-meta">{r.order ?? "—"}</span> },
    {
      key: "name",
      header: "标的",
      width: "1.8fr",
      render: (r) => {
        // 批5:标签用 concept_tags[0]/popularity_tag(无 industry → 不伪造行业)。
        const tag = r.concept_tags?.[0] ?? r.popularity_tag ?? null;
        return (
          <span className="flex min-w-0 flex-col">
            <span className="flex min-w-0 items-center gap-sp-1">
              <span className="truncate text-primary">{r.name ?? r.ts_code ?? "—"}</span>
              {tag ? <Badge tone="info">{tag}</Badge> : null}
            </span>
            <Num value={r.ts_code ?? null} kind="code" className="text-[11px] text-meta" />
          </span>
        );
      },
    },
    { key: "pct", header: "涨跌幅", width: "1fr", align: "right", render: (r) => <Num value={r.pct_chg ?? null} kind="pct" pctMode="percent" tone="auto" /> },
    { key: "hot", header: "热度", width: "0.9fr", align: "right", render: (r) => <Num value={r.hot_score ?? null} kind="large" className="text-secondary" /> },
  ];
  return (
    <Card>
      <SectionHeader
        title="热度榜"
        meta={
          <span className="flex items-center gap-sp-2">
            <SourceBadge label="人气榜" endpoint="/hot/stocks" />
            <FreshnessBadge at={hot.data?.fetched_at} />
          </span>
        }
      />
      <CardBody className="py-sp-1">
        <DataBlock query={hot} isEmpty={(d) => d.items.length === 0} empty={<EmptyState title="暂无热度数据" />} errorMessage="热度榜读取失败">
          {(data) => (
            <DataTable
              columns={cols}
              rows={data.items}
              rowKey={(r, i) => `${r.ts_code ?? i}`}
              onRowClick={(r) => r.ts_code && nav(`/s/${r.ts_code}`)}
              maxHeight={maxHeight}
            />
          )}
        </DataBlock>
      </CardBody>
    </Card>
  );
}
