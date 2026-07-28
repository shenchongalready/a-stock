import { useNavigate } from "react-router-dom";
import { Card, SectionHeader, CardBody } from "@/components/data/Card";
import { DataBlock, EmptyState } from "@/components/ui/DataBlock";
import { SourceBadge } from "@/components/data/SourceBadge";
import { FreshnessBadge } from "@/components/data/FreshnessBadge";
import { useHoldingsNews as useHoldingsNewsQuery } from "@/api/hooks/news";
import { TargetedNews } from "@/features/news/TargetedNews";
import { SourceText } from "@/components/data/SourceText";
import { safeExternalUrl } from "@/lib/safeExternalUrl";
import type { NewsRow } from "@/api/schemas/news";
import { RelatedIndustryChips } from "@/features/news/RelatedIndustryChips";

export function HoldingsNewsList({ rows }: { rows: NewsRow[] }) {
  return (
    <ul className="divide-y divide-hairline">
      {rows.slice(0, 5).map((n, i) => {
        const safeUrl = safeExternalUrl(n.url);
        return (
          <li key={n.id != null ? String(n.id) : i} className="py-sp-2">
            {safeUrl ? (
              <a href={safeUrl} target="_blank" rel="noopener noreferrer" className="line-clamp-2 text-sm text-primary hover:text-brand-hover">
                {n.title}
              </a>
            ) : <p className="line-clamp-2 text-sm text-primary">{n.title}</p>}
            <RelatedIndustryChips industries={n.related_industries} className="mt-sp-1" />
            <div className="mt-0.5 flex items-center gap-sp-2 text-xs text-meta">
              <SourceText value={n.source} />
              <FreshnessBadge at={n.published_at ?? n.created_at} />
            </div>
          </li>
        );
      })}
    </ul>
  );
}

/** 持仓相关新闻(PAGESPEC §1 `.dc 368`)。FE-7 P1:顶部定向新闻小节(候选+持仓定向抓取全集·K-5)。 */
export function HoldingsNews() {
  const navigate = useNavigate();
  const q = useHoldingsNewsQuery();
  return (
    <Card>
      <SectionHeader
        title="持仓相关新闻"
        meta={<SourceBadge label="新闻" endpoint="/news/holdings" />}
        action={
          <button type="button" onClick={() => navigate("/market")} className="text-xs text-brand hover:text-brand-hover">
            市场 ›
          </button>
        }
      />
      <CardBody className="py-sp-1">
        <TargetedNews limit={3} />
      </CardBody>
      <CardBody className="py-sp-1">
        <DataBlock query={q} skeletonHeight={340} isEmpty={(d) => d.news.length === 0} empty={<EmptyState title="暂无持仓相关新闻" />}>
          {(d) => <HoldingsNewsList rows={d.news} />}
        </DataBlock>
      </CardBody>
    </Card>
  );
}
