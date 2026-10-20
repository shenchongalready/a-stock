import { DataBlock, EmptyState } from "@/components/ui/DataBlock";
import { StatCell } from "@/components/data/StatCell";
import { Num } from "@/components/ui/Num";
import { useFundFlow } from "@/api/hooks/symbol";
import { pickNum, Pane, SourcePending } from "./util";
import { Meter } from "@/components/ui/Meter";

/** point 日期 → 8 位 YYYYMMDD(trade_date 优先,回退 trade_time/time;真机 intraday 全同日 → 按日归并)。 */
function dayKey(h: Record<string, unknown>): string {
  const raw = String(h.trade_date ?? h.trade_time ?? h.time ?? "");
  const digits = raw.replace(/\D/g, "");
  return digits.slice(0, 8);
}
/** YYYYMMDD → MM-DD。 */
function fmtMd(d: string): string {
  return d.length >= 8 ? `${d.slice(4, 6)}-${d.slice(6, 8)}` : d;
}

/** 净流入横向柱图(近5日:按 trade_date 归并每日末点 = 日末累计;真机 intraday 全同日 → 归并后仅 1 日、诚实标注)。net>0 红流入 / net<0 绿流出。 */
function NetFlowBars({ points }: { points: Record<string, unknown>[] }) {
  // 按日归并:同一 trade_date 保留最后一点(末点=日末累计),消真机 intraday「5× 同日」。
  const byDay = new Map<string, number>();
  for (const h of points) {
    const day = dayKey(h);
    const net = pickNum(h, "main_net") ?? pickNum(h, "main_net_amt") ?? pickNum(h, "net");
    if (day && net != null) byDay.set(day, net); // 后写覆盖 = 该日末点
  }
  const rows = [...byDay.entries()]
    .sort(([a], [b]) => a.localeCompare(b))
    .slice(-5)
    .map(([day, net]) => ({ date: fmtMd(day), net }));
  if (rows.length === 0) return <p className="text-xs text-meta">资金序列暂无点位(/quote/fund-flow points 真机不稳),用上方主力净额单值,不假装序列。</p>;
  const max = Math.max(...rows.map((r) => Math.abs(r.net as number)), 1);
  return (
    <>
      <ul className="flex flex-col gap-sp-2">
        {rows.map((r, i) => (
          <li key={i} className="flex items-center gap-sp-2">
            <span className="w-16 shrink-0 text-[11px] text-meta">{r.date || `#${i + 1}`}</span>
            <Meter
              kind="diverging"
              value={(((r.net as number) >= 0 ? 1 : -1) * (Math.abs(r.net as number) / max)) * 50}
              className="flex-1"
              aria-label="资金净流"
            />
            <Num value={r.net} kind="large" tone="auto" className="w-20 text-right text-[11px]" />
          </li>
        ))}
      </ul>
      {rows.length < 5 ? <p className="mt-sp-1 text-[11px] text-meta">序列不全(仅 {rows.length} 点 · 上游数据质量缺口),不补齐、不伪造。</p> : null}
    </>
  );
}

/** B1 资金 tab(`.dc 2324-2352`):左 主力净额 + 近5日净流入(points[].main_net,不稳→有几点渲几点)| 右 五档盘口(真无→占位)。 */
export function FundFlowUnavailable({ reason }: { reason: string }) {
  return <EmptyState title="资金流暂不可用" description={<>上游降级:{reason}</>} />;
}

export function FundTab({ code }: { code: string }) {
  const q = useFundFlow(code);
  return (
    <DataBlock query={q} skeletonHeight={195} errorMessage="资金流读取失败">
      {(f) => {
        // schema 边界已把不可信 provider error 投影为固定中文分类；不提供 raw 技术详情。
        if (f.error)
          return <FundFlowUnavailable reason={f.error} />;
        const mainNet = f.main_net_sum ?? pickNum(f.summary, "main_net_amt") ?? pickNum(f.latest, "main_net_amt");
        const points = (f.points ?? []) as Record<string, unknown>[];
        return (
          <div className="grid grid-cols-1 gap-sp-4 lg:grid-cols-[1.4fr_1fr]">
            <Pane title="主力资金" note="日累计">
              {/* P2-A:main_net_pct 字段不存在(fund-flow 无)→ 去「主力净占比」,不伪造。 */}
              <div className="grid grid-cols-2 gap-sp-3">
                <StatCell label="主力净额" value={<Num value={mainNet} kind="large" tone="auto" sig />} />
                <StatCell label="超大单净额" value={<Num value={pickNum(f.summary, "super_big_net") ?? pickNum(f.latest, "super_big_net")} kind="large" tone="auto" />} />
              </div>
              <div className="mt-sp-2">
                <span className="text-[11px] text-meta">近5日净流入</span>
                <NetFlowBars points={points} />
              </div>
            </Pane>
            <Pane title="五档盘口">
              <SourcePending title="五档盘口" detail="指南无盘口端点、确认真无 → 诚实占位,不伪造。" />
            </Pane>
          </div>
        );
      }}
    </DataBlock>
  );
}
