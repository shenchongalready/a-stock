import { DataBlock, EmptyState } from "@/components/ui/DataBlock";
import { Badge } from "@/components/ui/Badge";
import { Num } from "@/components/ui/Num";
import { FreshnessBadge } from "@/components/data/FreshnessBadge";
import { useNews } from "@/api/hooks/news";
import { useResearchSignals } from "@/api/hooks/research";
import type { TargetPriceConsensus } from "@/api/schemas/research";
import { TargetedNews } from "@/features/news/TargetedNews";
import { stockRelevanceTier } from "@/features/news/relevance";
import { Pane } from "./util";
import { SourceText } from "@/components/data/SourceText";
import { safeExternalUrl } from "@/lib/safeExternalUrl";
import type { NewsRow } from "@/api/schemas/news";
import { RelatedIndustryChips } from "@/features/news/RelatedIndustryChips";
import { newsSentimentTone } from "@/features/news/sentiment";

/** 评级 / 评级变动 → tone(上调/买入=红,下调/卖出=绿)。 */
function ratingTone(s?: string | null): "bull" | "bear" | "neutral" {
  if (!s) return "neutral";
  if (/买入|增持|上调|推荐|overweight|buy|上修/i.test(s)) return "bull";
  if (/卖出|减持|下调|回避|underweight|sell|下修/i.test(s)) return "bear";
  return "neutral";
}

/**
 * 目标价共识行(FUNC-004 P1-3):对象真形 {count,low,high,avg_mid,…}。
 * count>0 显「N 家」;low+high 齐显区间,否则 avg_mid 有值显单值(均值);全无可显键则整行不渲。
 */
function ConsensusLine({ c }: { c: TargetPriceConsensus }) {
  if (c == null) return null;
  const hasCount = c.count != null && c.count > 0;
  const hasRange = c.low != null && c.high != null;
  const hasMid = c.avg_mid != null;
  if (!hasCount && !hasRange && !hasMid) return null;
  return (
    <span className="text-xs text-meta">
      目标价共识
      {hasCount ? ` ${c.count} 家` : ""}
      {hasRange ? (
        <> · <Num value={c.low ?? null} kind="price" className="text-secondary" />–<Num value={c.high ?? null} kind="price" className="text-secondary" /></>
      ) : hasMid ? (
        <> · <Num value={c.avg_mid ?? null} kind="price" className="text-secondary" />(均值)</>
      ) : null}
    </span>
  );
}

/** 机构研报评级右栏(B6 补接:/research/stocks/{code}/signals)。 */
function ResearchSignals({ code }: { code: string }) {
  const q = useResearchSignals(code);
  return (
    <DataBlock query={q} skeletonHeight={460} isEmpty={(d) => !d.summary && d.items.length === 0} empty={<EmptyState title="暂无机构评级" />} errorMessage="机构评级读取失败">
      {(sig) => (
        <div className="flex flex-col gap-sp-2">
          {sig.summary ? (
            <div className="flex flex-wrap items-center gap-sp-2 rounded-card border border-line bg-sunken px-sp-3 py-sp-2">
              {sig.summary.consensus ? <Badge tone={ratingTone(sig.summary.consensus)}>{sig.summary.consensus}</Badge> : null}
              {sig.summary.latest_rating ? <span className="text-xs text-secondary">最新 {sig.summary.latest_rating}</span> : null}
              {/* FUNC-004 P1-3:consensus 真形=对象——「N 家 · low–high」优先,区间缺退 avg_mid 单值;
                  键缺显啥有渲啥、null 不渲不造(坏形已由 schema .catch(null) 整体置空,不进此分支)。 */}
              <ConsensusLine c={sig.summary.target_price_consensus} />
            </div>
          ) : null}
          <ul className="divide-y divide-hairline">
            {sig.items.slice(0, 6).map((it, i) => (
              <li key={i} className="flex items-center gap-sp-2 py-sp-2 text-xs">
                <span className="min-w-0 flex-1 truncate text-primary">{it.org_name ?? "—"}</span>
                {it.rating ? <Badge tone={ratingTone(it.rating)}>{it.rating}</Badge> : null}
                {it.rating_change ? <span className={`text-[11px] ${ratingTone(it.rating_change) === "bull" ? "text-bull-text" : ratingTone(it.rating_change) === "bear" ? "text-bear-text" : "text-meta"}`}>{it.rating_change}</span> : null}
                {it.target_price != null ? <Num value={it.target_price} kind="price" className="w-16 text-right text-secondary" /> : null}
                {it.publish_date ? <span className="w-16 shrink-0 text-right text-[10px] text-meta">{it.publish_date}</span> : null}
              </li>
            ))}
          </ul>
        </div>
      )}
    </DataBlock>
  );
}

export function SymbolNewsList({ rows, code }: { rows: NewsRow[]; code: string }) {
  return (
    <ul className="divide-y divide-hairline">
      {rows.slice(0, 10).map((n, i) => {
        const rel = stockRelevanceTier(n.matched_stocks, code);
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
              {rel ? <Badge tone={rel.tone}>{rel.tier}</Badge> : null}
              {n.sentiment ? <Badge tone={newsSentimentTone(n.sentiment)}>{n.sentiment}</Badge> : null}
              <SourceText value={n.source} />
              <FreshnessBadge at={n.published_at ?? n.created_at} />
            </div>
          </li>
        );
      })}
    </ul>
  );
}

/** B6 新闻研报 tab(`.dc 2469-2498`):左 定向新闻(FE-7/K-5)+ 快讯 + 情绪 tag | 右 机构研报评级(补接真端点)。 */
export function NewsTab({ code }: { code: string }) {
  const q = useNews({ ts_code: code, limit: 10 });
  return (
    <div className="grid grid-cols-1 gap-sp-4 lg:grid-cols-[1.4fr_1fr]">
      <Pane title="快讯">
        {/* FE-7 P1:该标的定向新闻流(查询上下文=定向;A-3 未产诚实空态)。 */}
        <TargetedNews tsCode={code} limit={5} />
        <DataBlock query={q} skeletonHeight={360} isEmpty={(d) => d.length === 0} empty={<EmptyState title="暂无相关新闻" />}>
          {(rows) => <SymbolNewsList rows={rows} code={code} />}
        </DataBlock>
      </Pane>
      <Pane title="机构研报评级">
        <ResearchSignals code={code} />
      </Pane>
    </div>
  );
}
