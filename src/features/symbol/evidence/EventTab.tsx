import { DataBlock, EmptyState } from "@/components/ui/DataBlock";
import { Num } from "@/components/ui/Num";
import { Badge } from "@/components/ui/Badge";
import { useEventsByStock, useAnnouncementInsights } from "@/api/hooks/symbol";
import type { AnnouncementInsight } from "@/api/schemas/symbol";
import { Pane } from "./util";
import { ChainMappingBlock } from "./ChainMappingBlock";
import { riskBadgeTone } from "@/lib/riskTone";

/** metrics 已在 zod 边界正向投影；此处只负责已知安全键的中文标签。 */
const METRIC_LABELS: Record<string, string> = {
  dividend_ratio: "分红比例%",
  yield_pct: "股息率%",
  revenue_yoy: "营收同比%",
  profit_yoy: "净利同比%",
  amount: "金额",
  parse_status: "解析状态",
  page_count: "附件页数",
  parsed_pages: "已解析页数",
};

function visibleMetrics(metrics: unknown): [string, string][] {
  const shown: [string, string][] = [];
  if (metrics && typeof metrics === "object") {
    for (const [k, v] of Object.entries(metrics as Record<string, unknown>)) {
      if (typeof v !== "number" && typeof v !== "string") continue;
      if (METRIC_LABELS[k]) shown.push([METRIC_LABELS[k], String(v)]);
    }
  }
  return shown;
}

/** 公告洞察右栏(B5 补接:announcement-insights)。 */
export function AnnouncementInsightList({ rows }: { rows: AnnouncementInsight[] }) {
  return (
    <ul className="flex flex-col gap-sp-2">
          {rows.slice(0, 6).map((a, i) => {
            const shown = visibleMetrics(a.metrics);
            return (
              <li key={i} className="border-b border-hairline pb-sp-2 last:border-0">
                <div className="flex items-center gap-sp-2">
                  {a.announcement_type ? <Badge tone="info">{a.announcement_type}</Badge> : null}
                  {a.risk_level ? <Badge tone={riskBadgeTone(a.risk_level)}>{a.risk_level}</Badge> : null}
                  {a.ann_date ? <span className="ml-auto text-[11px] text-meta">{a.ann_date}</span> : null}
                </div>
                {a.title ? <p className="mt-0.5 truncate text-sm text-primary">{a.title}</p> : null}
                {a.key_points && a.key_points.length > 0 ? (
                  <ul className="mt-0.5 list-disc pl-sp-4 text-[11px] text-secondary">
                    {a.key_points.slice(0, 3).map((k, j) => (
                      <li key={j} className="line-clamp-1">{k}</li>
                    ))}
                  </ul>
                ) : null}
                {shown.length > 0 ? (
                  <div className="mt-0.5 flex flex-wrap gap-sp-2 text-[11px] text-meta">
                    {shown.map(([label, v]) => (
                      <span key={label}>{label} <span className="num text-secondary">{v}</span></span>
                    ))}
                  </div>
                ) : null}
              </li>
            );
          })}
    </ul>
  );
}

function AnnouncementInsights({ code }: { code: string }) {
  const q = useAnnouncementInsights(code);
  return (
    <DataBlock query={q} skeletonHeight={460} isEmpty={(d) => d.length === 0} empty={<EmptyState title="暂无公告洞察" />} errorMessage="公告洞察读取失败">
      {(rows) => (
        <AnnouncementInsightList rows={rows} />
      )}
    </DataBlock>
  );
}

/** B5 事件公告 tab(`.dc 2434-2465`):左 事件影响 T+N(evEvents)| 右 公告洞察(诚实占位)。 */
export function EventTab({ code }: { code: string }) {
  const q = useEventsByStock(code);
  return (
    <div className="grid grid-cols-1 gap-sp-4 lg:grid-cols-[1.2fr_1fr]">
      <Pane title="事件影响 T+N">
        <DataBlock query={q} skeletonHeight={460} isEmpty={(d) => d.length === 0} empty={<EmptyState title="暂无事件影响" />}>
          {(rows) => (
            <ul className="flex flex-col gap-sp-2">
              {rows.slice(0, 8).map((e, i) => (
                <li key={i} className="border-b border-hairline pb-sp-2 last:border-0">
                  <div className="flex items-center gap-sp-2">
                    {e.impact_direction ? (
                      <Badge tone={/利好|positive|up/i.test(e.impact_direction) ? "bull" : "bear"}>{e.impact_direction}</Badge>
                    ) : null}
                    <span className="truncate text-sm text-primary">{e.event_title ?? "—"}</span>
                    {e.impact_level ? <span className="ml-auto text-xs text-meta">{e.impact_level}</span> : null}
                  </div>
                  {e.event_summary ? <p className="mt-0.5 line-clamp-2 text-xs text-secondary">{e.event_summary}</p> : null}
                  {/* T+N 验证窗口收益(market_validation) */}
                  {e.market_validation?.window || e.market_validation?.return_pct != null ? (
                    <p className="mt-0.5 flex items-center gap-sp-2 text-[11px] text-meta">
                      <span>验证 {e.market_validation?.window ?? "T+N"}</span>
                      {e.market_validation?.return_pct != null ? <Num value={e.market_validation.return_pct} kind="pct" pctMode="percent" tone="auto" /> : null}
                      {e.market_validation?.summary ? <span className="truncate">{e.market_validation.summary}</span> : null}
                    </p>
                  ) : null}
                </li>
              ))}
            </ul>
          )}
        </DataBlock>
      </Pane>
      <Pane title="公告洞察">
        <AnnouncementInsights code={code} />
      </Pane>
      {/* FE-5(K-4):产业链映射子块(通栏;topic/节点/验证统计/引用回放,无引用不渲断言)。 */}
      <div className="lg:col-span-2">
        <ChainMappingBlock code={code} />
      </div>
    </div>
  );
}
