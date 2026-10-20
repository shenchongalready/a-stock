import { MemoryRouter } from "react-router-dom";
import type { NewsRow } from "@/api/schemas/news";
import { Card, CardBody, SectionHeader } from "@/components/data/Card";
import { MarketNewsList } from "./MarketNewsTab";

const NOW = new Date("2026-07-10T12:00:00+08:00");

function row(
  id: number,
  title: string,
  publishedAt: string,
  sentiment: string | null = null,
  relatedIndustries: string[] | null = null,
): NewsRow {
  return {
    id,
    title,
    summary: "标题和相对时间均来自原始新闻，不改写为当前日。",
    source: "市场资讯源",
    url: null,
    published_at: publishedAt,
    created_at: null,
    sentiment,
    matched_ts_codes: id % 2 === 0 ? ["600519.SH"] : [],
    matched_stocks: [],
    related_ts_codes: null,
    related_industries: relatedIndustries,
    themes: null,
  };
}

const historicalFirst = [
  row(1, "2026-01-10 股东人数源日期记录", "2026-01-10T00:00:00+08:00", "中性"),
  row(2, "2026-03-18 现金分红源日期记录", "2026-03-18T00:00:00+08:00", "利好"),
  row(3, "2026-06-30 融资余额源日期记录", "2026-06-30T00:00:00+08:00", "中性"),
  row(4, "11:50 新鲜但位于第四行", "2026-07-10T11:50:00+08:00", "利好"),
];

const freshFirst = [
  row(5, "11:59 即时公司公告", "2026-07-10T11:59:00+08:00", "利好", ["半导体", "人工智能", "算力", "信息技术", "半导体"]),
  row(6, "11:54 行业资金更新", "2026-07-10T11:54:00+08:00", "中性", ["新能源"]),
  row(7, "11:45 SLA 边界新闻", "2026-07-10T11:45:00+08:00", "中性", [`超长行业-${"甲".repeat(40)}`]),
  row(8, "12:01 未来时间必须中性", "2026-07-10T12:01:00+08:00", "中性"),
];

/** FE-AUDIT-012B：历史源日期中性、15 分钟内实时，动画仅限前三行。 */
export const MixedFreshness = () => (
  <MemoryRouter>
    <div className="grid w-full max-w-[1180px] grid-cols-1 gap-sp-4 bg-page p-sp-4 lg:grid-cols-2">
      <Card>
        <SectionHeader title="前三行均为历史源日期" meta={<span className="text-xs text-meta">第四行新鲜但不脉冲</span>} />
        <CardBody><MarketNewsList rows={historicalFirst} now={NOW} /></CardBody>
      </Card>
      <Card>
        <SectionHeader title="15 分钟 SLA 混合态" meta={<span className="text-xs text-meta">未来时间保持中性</span>} />
        <CardBody><MarketNewsList rows={freshFirst} now={NOW} /></CardBody>
      </Card>
    </div>
  </MemoryRouter>
);
