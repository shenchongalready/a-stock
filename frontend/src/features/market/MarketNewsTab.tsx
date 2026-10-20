import { useEffect, useState } from "react";
import { useNavigate } from "react-router-dom";
import { Card, SectionHeader, CardBody } from "@/components/data/Card";
import { Tabs } from "@/components/ui/Tabs";
import { DataBlock, EmptyState } from "@/components/ui/DataBlock";
import { Badge, Dot } from "@/components/ui/Badge";
import { Num } from "@/components/ui/Num";
import { FreshnessBadge } from "@/components/data/FreshnessBadge";
import { SourceBadge } from "@/components/data/SourceBadge";
import { useNews, useHoldingsNews } from "@/api/hooks/news";
import { useMacroEventProbabilities } from "@/api/hooks/market";
import type { NewsRow } from "@/api/schemas/news";
import { Meter } from "@/components/ui/Meter";
import { SourceText } from "@/components/data/SourceText";
import { marketNewsFreshnessState } from "./marketNewsFreshness";
import { safeExternalUrl } from "@/lib/safeExternalUrl";
import { RelatedIndustryChips } from "@/features/news/RelatedIndustryChips";
import { newsSentimentTone } from "@/features/news/sentiment";

/** mkNews(PAGESPEC §6 `.dc 1550`):左 7×24 快讯(全部/持仓/利好)| 右 Polymarket 概率温度计(占位)。 */
export function MarketNewsTab() {
  return (
    <div className="grid grid-cols-1 gap-sp-3 lg:grid-cols-[1.7fr_1fr]">
      <Card>
        <SectionHeader title="7×24 快讯" meta={<SourceBadge label="资讯流" endpoint="/news" />} />
        <CardBody>
          <Tabs
            items={[
              { value: "all", label: "全部", content: <NewsFeed scope="all" /> },
              { value: "holdings", label: "持仓", content: <NewsFeed scope="holdings" /> },
              { value: "bull", label: "利好", content: <NewsFeed scope="bull" /> },
            ]}
          />
        </CardBody>
      </Card>
      <PolymarketGauge />
    </div>
  );
}

function NewsFeed({ scope }: { scope: "all" | "holdings" | "bull" }) {
  const all = useNews({ limit: 40 });
  const holdings = useHoldingsNews();
  if (scope === "holdings") {
    return (
      <DataBlock query={holdings} isEmpty={(d) => d.news.length === 0} empty={<EmptyState title="持仓暂无相关快讯" />} errorMessage="持仓快讯读取失败">
        {(d) => <MarketNewsList rows={d.news} />}
      </DataBlock>
    );
  }
  return (
    <DataBlock
      query={all}
      isEmpty={(d) => (scope === "bull" ? d.filter((n) => newsSentimentTone(n.sentiment) === "bull") : d).length === 0}
      empty={<EmptyState title={scope === "bull" ? "暂无利好快讯" : "暂无快讯"} />}
      errorMessage="快讯读取失败"
    >
      {(rows) => <MarketNewsList rows={scope === "bull" ? rows.filter((n) => newsSentimentTone(n.sentiment) === "bull") : rows} />}
    </DataBlock>
  );
}

/** Top-N 快讯列表：源时间决定实时态，序号只限制最多前三行动画。 */
export function MarketNewsList({ rows, now }: { rows: NewsRow[]; now?: number | Date }) {
  const nav = useNavigate();
  const [runtimeNow, setRuntimeNow] = useState(() => Date.now());
  const evaluatedRows = rows.slice(0, 40).map((row, index) => {
    const sourceTime = row.published_at ?? row.created_at;
    return { row, sourceTime, freshness: marketNewsFreshnessState(sourceTime, index, now ?? runtimeNow) };
  });
  const nextExpiryAt = evaluatedRows.reduce<number | null>((nearest, { freshness }) => {
    if (freshness.expiresAt == null) return nearest;
    return nearest == null ? freshness.expiresAt : Math.min(nearest, freshness.expiresAt);
  }, null);

  useEffect(() => {
    if (now !== undefined || nextExpiryAt == null) return;
    const timeoutId = window.setTimeout(
      () => setRuntimeNow(Date.now()),
      Math.max(0, nextExpiryAt - Date.now()),
    );
    return () => window.clearTimeout(timeoutId);
  }, [nextExpiryAt, now, rows]);

  return (
    <ul className="flex max-h-[520px] flex-col divide-y divide-hairline overflow-y-auto">
      {evaluatedRows.map(({ row: n, sourceTime, freshness }, i) => {
        const safeUrl = safeExternalUrl(n.url);
        return (
          <li key={n.id != null ? String(n.id) : i} className="flex gap-sp-3 py-sp-2">
            <div className="flex w-16 shrink-0 flex-col items-start gap-sp-1">
              <Dot tone={freshness.tone} pulse={freshness.pulse} />
              <FreshnessBadge at={sourceTime} className="text-[10px]" />
            </div>
            <div className="flex min-w-0 flex-1 flex-col gap-sp-1">
              <div className="flex items-center gap-sp-2">
                {safeUrl ? (
                  <a href={safeUrl} target="_blank" rel="noopener noreferrer" className="line-clamp-2 flex-1 text-sm text-primary hover:text-brand-hover">
                    {n.title}
                  </a>
                ) : <p className="line-clamp-2 flex-1 text-sm text-primary">{n.title}</p>}
                {n.sentiment ? <Badge tone={newsSentimentTone(n.sentiment)}>{n.sentiment}</Badge> : null}
              </div>
              {n.summary ? <p className="line-clamp-1 text-xs text-secondary">{n.summary}</p> : null}
              <RelatedIndustryChips industries={n.related_industries} />
              <div className="flex flex-wrap items-center gap-sp-1">
                <SourceText value={n.source} className="text-[10px] text-meta" />
                {/* 关联代码 chips ← matched_ts_codes[] */}
                {(n.matched_ts_codes ?? []).slice(0, 4).map((code) => (
                  <button
                    key={code}
                    type="button"
                    onClick={() => nav(`/s/${code}`)}
                    className="rounded-chip bg-sunken px-sp-1 py-0.5 transition-colors hover:bg-page"
                  >
                    <Num value={code} kind="code" className="text-[10px] text-secondary" />
                  </button>
                ))}
              </div>
            </div>
          </li>
        );
      })}
    </ul>
  );
}

/** 概率温度计(批5:接真 /macro/event-probabilities;question/outcome/probability 条/end_date + disclaimer)。 */
function PolymarketGauge() {
  const q = useMacroEventProbabilities();
  return (
    <Card>
      <SectionHeader title="概率温度计" meta={<span className="text-[11px] text-meta">Polymarket</span>} />
      <CardBody>
        <DataBlock query={q} isEmpty={(d) => d.rows.length === 0} empty={<EmptyState kind="nodata" title="暂无事件概率" description="仅作市场情绪参考 · 非投资依据。" />} errorMessage="事件概率读取失败">
          {(d) => (
            <div className="flex flex-col gap-sp-3">
              <ul className="flex flex-col gap-sp-3">
                {d.rows.slice(0, 8).map((r, i) => {
                  const p = r.probability == null ? null : Math.max(0, Math.min(100, r.probability <= 1 ? r.probability * 100 : r.probability));
                  return (
                    <li key={i} className="flex flex-col gap-sp-1">
                      <div className="flex items-start justify-between gap-sp-2">
                        <span className="line-clamp-2 text-xs text-primary">{r.question ?? "—"}</span>
                        {r.end_date ? <span className="shrink-0 text-[10px] text-meta">{r.end_date}</span> : null}
                      </div>
                      <div className="flex items-center gap-sp-2">
                        <Meter value={p} tone="brand" className="flex-1" aria-label="市场概率" />
                        <span className="num w-16 text-right text-xs text-secondary">{r.outcome ? `${r.outcome} ` : ""}{p != null ? `${Math.round(p)}%` : "—"}</span>
                      </div>
                    </li>
                  );
                })}
              </ul>
              <p className="text-[10px] text-meta">{d.disclaimer ?? "仅作市场情绪参考 · 非投资依据。"}</p>
            </div>
          )}
        </DataBlock>
      </CardBody>
    </Card>
  );
}
