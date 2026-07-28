import { useState } from "react";
import { useNavigate } from "react-router-dom";
import { Zap } from "lucide-react";
import { Card, CardBody } from "@/components/data/Card";
import { DataBlock, EmptyState } from "@/components/ui/DataBlock";
import { Badge } from "@/components/ui/Badge";
import { ConfidenceMeter } from "@/components/data/ConfidenceMeter";
import { SourceBadge } from "@/components/data/SourceBadge";
import { FreshnessBadge } from "@/components/data/FreshnessBadge";
import { Button } from "@/components/ui/Button";
import { useEventChains } from "@/api/hooks/market";
import type { EventChain, EventChainsResponse } from "@/api/schemas/market";
import { AddToPoolButton } from "@/features/pool/AddToPoolButton";
import { toRatio } from "@/lib/semantics";

/** 置信 → 0–1 ratio(后端可能给 0–1 或 0–100;>1 视作百分比)。 */

/** mkEvents(PAGESPEC §6 `.dc 1603`):事件链 = 暗色叙事头 + 催化剂→标的。 */
export function MarketEventsTab() {
  const [offset, setOffset] = useState(0);
  const q = useEventChains({ limit: 20, offset });
  return (
    <div className="flex flex-col gap-sp-2">
      <div className="flex flex-wrap items-center gap-sp-2">
        <SourceBadge label="事件链" endpoint="/events/chains" />
        <span className="text-xs text-meta">响应生成</span>
        <FreshnessBadge at={q.data?.generated_at} />
      </div>
      <DataBlock query={q} isEmpty={(d) => d.rows.length === 0} empty={<EmptyState title="暂无事件链" description="催化剂→标的的事件链待后端回数(不伪造)" />} errorMessage="事件链读取失败">
        {(page) => (
          <MarketEventsContent
            page={page}
            isFetching={q.isFetching}
            onPrevious={() => setOffset(Math.max(0, page.offset - page.limit))}
            onNext={() => setOffset(page.offset + page.limit)}
          />
        )}
      </DataBlock>
    </div>
  );
}

/** 只挂载当前页 rich cards；翻页由 query key 切换并通过 signal 取消旧请求。 */
export function MarketEventsContent({
  page,
  isFetching = false,
  onPrevious,
  onNext,
}: {
  page: EventChainsResponse;
  isFetching?: boolean;
  onPrevious?: () => void;
  onNext?: () => void;
}) {
  const start = page.total > 0 && page.rows.length > 0 ? page.offset + 1 : 0;
  const end = Math.min(page.offset + page.rows.length, page.total);
  const canPrevious = page.offset > 0;
  const canNext = page.offset + page.rows.length < page.total;

  return (
    <div className="flex flex-col gap-sp-3">
      <div className="flex flex-wrap items-center justify-between gap-sp-2 text-xs text-meta">
        <span className="num tabular-nums">已显示 {start}–{end}/{page.total}（每页 {page.limit} 条）</span>
        <span className="flex items-center gap-sp-2">
          <Button size="sm" onClick={onPrevious} disabled={!canPrevious || isFetching}>上一页</Button>
          <Button size="sm" onClick={onNext} disabled={!canNext || isFetching}>下一页</Button>
        </span>
      </div>
      {page.rows.map((c, i) => (
        <ChainCard key={c.id != null ? String(c.id) : `${page.offset}-${i}`} chain={c} />
      ))}
    </div>
  );
}

function ChainCard({ chain }: { chain: EventChain }) {
  const nav = useNavigate();
  const conf = toRatio(chain.confidence);
  // FE-HANDOFF-031:narrative 是 object,level/title/正文/摘要均取自其中。
  const n = chain.narrative;
  return (
    <Card>
      {/* 事件叙事是证据内嵌层，不与页面主条争夺焦点。 */}
      <div className="flex flex-col gap-sp-2 border-b border-hairline bg-sunken p-sp-4">
        <div className="flex flex-wrap items-center gap-sp-2">
          {/* 批5:category 宏观叙事分类标签(非 narrative_type) */}
          {n?.category ? <Badge tone="info">{n.category}</Badge> : null}
          {n?.impact_level ? <Badge tone="brand">{n.impact_level}</Badge> : null}
          <span className="text-sm font-semibold text-primary">{n?.name ?? "事件链"}</span>
          {conf != null ? <span className="num ml-auto text-xs tabular-nums text-secondary">置信 {Math.round(conf * 100)}%</span> : null}
        </div>
        {n?.narrative ? <p className="text-sm leading-relaxed text-secondary">{n.narrative}</p> : null}
        {n?.summary ? <p className="text-xs text-meta">{n.summary}</p> : null}
      </div>

      {/* 催化剂 → 标的 */}
      <CardBody className="py-sp-1">
        {chain.catalysts.length === 0 ? (
          <p className="py-sp-2 text-xs text-meta">暂无催化剂明细</p>
        ) : (
          <ul className="divide-y divide-hairline">
            {chain.catalysts.map((cat, i) => (
              <li key={i} className="flex flex-col gap-sp-2 py-sp-3">
                <div className="flex flex-wrap items-center gap-sp-2">
                  {/* 批5:催化剂闪电图标 */}
                  <Zap size={13} className="shrink-0 text-warn" aria-hidden />
                  {(cat.event_type ?? cat.type) ? <Badge tone="info">{cat.event_type ?? cat.type}</Badge> : null}
                  {cat.title ? <span className="text-sm text-primary">{cat.title}</span> : null}
                  {cat.time ? <span className="text-xs text-meta">{cat.time}</span> : null}
                  <ConfidenceMeter value={toRatio(cat.confidence)} className="ml-auto" />
                </div>
                {cat.targets.length > 0 ? (
                  <div className="flex flex-wrap gap-sp-1">
                    {cat.targets.map((t, j) => {
                      // FE-HANDOFF-031:target 用 stock_name + impact_direction(利好红/利空绿)。
                      const dir = t.impact_direction;
                      const dirCls = dir && /利好|positive|看多/i.test(dir) ? "text-bull-text" : dir && /利空|negative|看空/i.test(dir) ? "text-bear-text" : "text-meta";
                      return (
                        <span key={t.ts_code ?? j} className="inline-flex items-center gap-sp-1">
                          <button
                            type="button"
                            disabled={!t.ts_code}
                            onClick={() => t.ts_code && nav(`/s/${t.ts_code}`)}
                            className="inline-flex items-center gap-sp-1 rounded-chip bg-sunken px-sp-2 py-sp-1 text-xs text-secondary transition-colors hover:bg-card active:bg-card disabled:cursor-default"
                          >
                            <span className="truncate text-primary">{t.stock_name ?? t.name ?? t.ts_code}</span>
                            {dir ? <span className={dirCls}>{dir}</span> : null}
                          </button>
                          {/* FE-1:事件影响标的一键入池(source=EVENT、引用事件链 id;与 chip 并列防嵌套 button)。 */}
                          {t.ts_code ? (
                            <AddToPoolButton compact items={[{ ts_code: t.ts_code, stock_name: t.stock_name ?? t.name }]} source="EVENT" sourceRefId={chain.id} label="加入候选池" />
                          ) : null}
                          {/* FE-5(K-4):有映射才标注来源与置信(mapping_id 存量 legacy=null 常态 → 不标注,诚实非造)。 */}
                          {t.mapping_id != null && t.mapping_confidence != null ? (
                            <span className="num text-[10px] text-meta" title={`产业链映射 #${t.mapping_id}`}>
                              映射 {Math.round(t.mapping_confidence * 100)}%
                            </span>
                          ) : null}
                        </span>
                      );
                    })}
                  </div>
                ) : null}
              </li>
            ))}
          </ul>
        )}
      </CardBody>
    </Card>
  );
}
