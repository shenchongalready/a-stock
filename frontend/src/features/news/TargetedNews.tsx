import { useMemo } from "react";
import { DataBlock, EmptyState } from "@/components/ui/DataBlock";
import { SourceBadge } from "@/components/data/SourceBadge";
import { FreshnessBadge } from "@/components/data/FreshnessBadge";
import { Badge } from "@/components/ui/Badge";
import { useNews } from "@/api/hooks/news";
import { usePositions } from "@/api/hooks/portfolio";
import type { NewsRow } from "@/api/schemas/news";
import { targetedNewsParams } from "./targeted";
import { stockRelevanceTier } from "./relevance";
import { SourceText } from "@/components/data/SourceText";
import { safeExternalUrl } from "@/lib/safeExternalUrl";
import { RelatedIndustryChips } from "./RelatedIndustryChips";

/**
 * FE-7 P1「定向新闻」共享小节(个股新闻 tab + 今日持仓新闻块两处复用):
 * 查询上下文即定向语义(`match_method=targeted_fetch` 返回全为定向)→ 小节头挂「定向新闻」来源徽标;
 * A-3 producer 未产 → 诚实空态「暂无定向新闻」,不伪造;每条带来源+新鲜度。
 */
export function TargetedNews({ tsCode, limit = 5 }: { tsCode?: string | null; limit?: number }) {
  const q = useNews(targetedNewsParams(tsCode, limit));
  // 复审口径:今日持仓块(无单一 code)→ 档取值域=**持仓 ∩ matched_stocks**(非全量 max);个股上下文不拉持仓。
  const positions = usePositions(undefined, { enabled: !tsCode });
  const holdingsScope = useMemo(
    () => (tsCode ? null : new Set((positions.data ?? []).map((p) => p.ts_code).filter((c): c is string => !!c))),
    [tsCode, positions.data],
  );
  return (
    <div className="flex flex-col gap-sp-1">
      <div className="flex items-center gap-sp-2 py-sp-1">
        <Badge tone="brand">定向</Badge>
        <SourceBadge label="定向新闻" endpoint="/news?match_method=targeted_fetch" />
      </div>
      <DataBlock query={q} isEmpty={(d) => d.length === 0} empty={<EmptyState title="暂无定向新闻" description="候选池/持仓定向抓取暂无新条目" />} errorMessage="定向新闻读取失败">
        {(rows) => <TargetedNewsList rows={rows.slice(0, limit)} scope={tsCode ?? holdingsScope} />}
      </DataBlock>
    </div>
  );
}

/**
 * 列表展示层(纯 props,story 可渲)。FE-HANDOFF-037 行级强度档(复审口径):
 * `scope` string(个股上下文)→ 按该 code 套档;Set(今日持仓块)→ **持仓 ∩ matched_stocks 交集** max,
 * 徽标**必带锚标的**(名/代码,title 带 ts_code 全指代);无 ≥0.85 → 不显强度(仍在定向流内,诚实)。
 */
export function TargetedNewsList({ rows, scope }: { rows: NewsRow[]; scope?: string | ReadonlySet<string> | null }) {
  const anchored = typeof scope !== "string"; // 多标的块必带锚;个股上下文页面本身即锚
  return (
    <ul className="divide-y divide-hairline">
      {rows.map((n, i) => {
        const rel = stockRelevanceTier(n.matched_stocks, scope);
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
              {rel ? (
                // 锚标的直接进徽标文本(多标的块);span title 带 ts_code 全指代。
                <span title={`${rel.tier} · ${rel.ts_code}`}>
                  <Badge tone={rel.tone}>
                    {rel.tier}
                    {anchored ? ` · ${rel.name ?? rel.ts_code}` : ""}
                  </Badge>
                </span>
              ) : null}
              <SourceText value={n.source} />
              <FreshnessBadge at={n.published_at ?? n.created_at} />
            </div>
          </li>
        );
      })}
    </ul>
  );
}
