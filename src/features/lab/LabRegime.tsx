import { Card, SectionHeader, CardBody } from "@/components/data/Card";
import { StatCell } from "@/components/data/StatCell";
import { DataBlock, EmptyState } from "@/components/ui/DataBlock";
import { DataTable, type Column } from "@/components/data/DataTable";
import { Num } from "@/components/ui/Num";
import { Badge } from "@/components/ui/Badge";
import { ConfidenceMeter } from "@/components/data/ConfidenceMeter";
import { SourceBadge } from "@/components/data/SourceBadge";
import { useMarketRegime } from "@/api/hooks/research";
import type { MarketRegime, factorDirectionSchema } from "@/api/schemas/research";
import type { z } from "zod";
import { toRatio } from "@/lib/semantics";

type FactorDir = z.infer<typeof factorDirectionSchema>;
const dirTone = (d?: string | null) => (/多|涨|正|up|bull/i.test(d ?? "") ? "bull" : /空|跌|负|down|bear/i.test(d ?? "") ? "bear" : "neutral");

/** labRegime(PAGESPEC §7 `.dc 992`):当前市场状态 + 风格因子近5日 + 因子方向监测(实证非预测)。 */
export function LabRegime() {
  const q = useMarketRegime();
  const dirCols: Column<FactorDir>[] = [
    { key: "factor", header: "因子", width: "1.4fr", render: (r) => <span className="truncate text-primary">{r.factor ?? "—"}</span> },
    { key: "ret", header: "近1年", width: "1fr", align: "right", render: (r) => <Num value={r.return_1y ?? null} kind="pct" pctMode="percent" tone="auto" /> },
    { key: "t", header: "t 值", width: "0.8fr", align: "right", render: (r) => <Num value={r.t_stat ?? null} kind="plain" digits={2} /> },
    { key: "ir", header: "IR", width: "0.8fr", align: "right", render: (r) => <Num value={r.ir ?? null} kind="plain" digits={2} /> },
    { key: "dir", header: "方向结论", width: "1fr", render: (r) => (r.direction ? <Badge tone={dirTone(r.direction)}>{r.direction}</Badge> : <span>—</span>) },
  ];
  return (
    <DataBlock query={q} isEmpty={(d: MarketRegime) => !d.market_label && Object.keys(d.signals).length === 0} empty={<EmptyState title="暂无市场状态" />} errorMessage="市场状态读取失败">
      {(d) => (
        <div className="flex flex-col gap-sp-3">
          <div className="grid grid-cols-1 gap-sp-3 lg:grid-cols-2">
            <Card>
              <SectionHeader title="当前市场状态" meta={<SourceBadge label="regime" endpoint="/analytics/market/regime" />} />
              <CardBody className="flex flex-col gap-sp-3">
                <span className="text-3xl font-bold tracking-tight text-primary">{d.market_label ?? "—"}</span>
                {d.market_phase ? <p className="text-xs leading-relaxed text-secondary">{d.market_phase}</p> : null}
                <ConfidenceMeter value={toRatio(d.confidence)} />
                {Object.keys(d.signals).length > 0 ? (
                  <div className="grid grid-cols-2 gap-sp-3 sm:grid-cols-3">
                    {/* FE-HANDOFF-033:signals 是 object(信号名→值)→ 遍历键值。 */}
                    {Object.entries(d.signals).slice(0, 6).map(([k, v]) => (
                      <StatCell
                        key={k}
                        label={k}
                        value={<Num value={typeof v === "number" || typeof v === "string" ? v : null} kind="plain" digits={2} />}
                      />
                    ))}
                  </div>
                ) : null}
              </CardBody>
            </Card>
            <Card>
              <SectionHeader title="风格因子 · 近 5 日" meta={<span className="text-xs text-meta">当前状态下的风格轮动</span>} />
              <CardBody>
                {/* FE-HANDOFF-033/批8 Codex 核:style_tilts 是 string[](无数值)→ 诚实 chips,不硬做条形图伪造数值。 */}
                <p className="mb-sp-2 text-[11px] text-meta">实证方向,非预测;后端仅返方向标签、无近 5 日数值 → 只渲方向 chips、不伪造数值条。</p>
                {d.style_tilts.length > 0 ? (
                  <div className="flex flex-wrap gap-sp-2">
                    {d.style_tilts.map((s, i) => (
                      <Badge key={i} tone={dirTone(s)}>{s}</Badge>
                    ))}
                  </div>
                ) : (
                  <p className="text-xs text-meta">暂无风格数据</p>
                )}
              </CardBody>
            </Card>
          </div>
          <Card>
            <SectionHeader title="因子方向监测" meta={<span className="text-xs text-meta">滚动累计收益 · 只读 · 实证方向非预测</span>} />
            <CardBody className="py-sp-1">
              {d.factor_direction.length > 0 ? (
                <DataTable columns={dirCols} rows={d.factor_direction} rowKey={(r, i) => `${r.factor ?? i}`} maxHeight={360} />
              ) : (
                // 批8 Codex 核:factor-direction-monitor/latest 404(无 snapshot)→ 诚实占位,不伪造方向表。
                <p className="py-sp-3 text-xs text-meta">因子方向监测端点(/analytics/.../factor-direction-monitor)暂未接入(404 无快照)→ 待后端补,不伪造。</p>
              )}
            </CardBody>
          </Card>
        </div>
      )}
    </DataBlock>
  );
}
