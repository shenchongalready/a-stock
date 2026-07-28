import { Card, SectionHeader, CardBody } from "@/components/data/Card";
import { StatCell } from "@/components/data/StatCell";
import { DataBlock, EmptyState } from "@/components/ui/DataBlock";
import { Num } from "@/components/ui/Num";
import { SourceBadge } from "@/components/data/SourceBadge";
import { usePortfolioAttribution } from "@/api/hooks/portfolio";
import type { Attribution } from "@/api/schemas/portfolio";
import { Meter } from "@/components/ui/Meter";

/** pfAttr(PAGESPEC §4 `.dc 1324`):左 收益归因因子贡献 | 右 归因汇总(批4 接真端点 /analytics/portfolio/attribution)。 */
export function PortfolioAttribution({ accountId }: { accountId?: string }) {
  const q = usePortfolioAttribution(accountId ? { account_id: accountId } : undefined);
  return (
    <DataBlock
      query={q}
      isEmpty={(d: Attribution) => d.available === false || d.factors.length === 0}
      empty={<EmptyState title="暂无归因" description={q.data?.note ?? "收益归因因子分解暂无样本。"} />}
      errorMessage="归因读取失败"
    >
      {(d) => {
        const maxAbs = Math.max(0.0001, ...d.factors.map((f) => Math.abs(f.contribution)));
        return (
          <div className="grid grid-cols-1 gap-sp-3 lg:grid-cols-[1.4fr_1fr]">
            <Card>
              <SectionHeader title={`收益归因 · 因子贡献${d.window ? `(${d.window})` : ""}`} meta={<SourceBadge label="收益归因" endpoint="/analytics/portfolio/attribution" />} />
              <CardBody>
                <p className="mb-sp-2 text-[11px] text-meta">超额收益按因子分解；当前接口不产出 t 值，对应列统一显示 —。</p>
                <ul className="flex flex-col gap-sp-2">
                  {d.factors.map((f, i) => {
                    const v = f.contribution;
                    const pct = (Math.abs(v) / maxAbs) * 50;
                    return (
                      <li key={`${f.name}-${i}`} className="flex items-center gap-sp-3 text-xs">
                        <span className="w-20 shrink-0 truncate text-secondary">{f.name}</span>
                        <Meter kind="diverging" value={(v >= 0 ? 1 : -1) * pct} className="h-3 flex-1" aria-label="因子归因" />
                        <Num value={v} kind="pct" pctMode="percent" tone="auto" className="w-14 text-right" />
                        {/* RL-02:裸 toFixed → <Num>(数字统一)。 */}
                        <span className="w-12 shrink-0 text-right text-[11px] text-meta">t <Num value={f.t_stat ?? null} kind="plain" digits={1} className="text-[11px]" /></span>
                      </li>
                    );
                  })}
                </ul>
              </CardBody>
            </Card>
            <Card>
              <SectionHeader title="归因汇总" />
              <CardBody className="grid grid-cols-2 gap-sp-4">
                <StatCell label="总超额" value={<Num value={d.total_excess ?? null} kind="pct" pctMode="percent" tone="auto" sig />} />
                <StatCell label="特异收益" value={<Num value={d.specific_return ?? null} kind="pct" pctMode="percent" tone="auto" sig />} />
                <StatCell label="残差" value={<Num value={d.residual ?? null} kind="pct" pctMode="percent" />} />
              </CardBody>
              <CardBody className="pt-0 text-[11px] text-meta">{d.note}</CardBody>
            </Card>
          </div>
        );
      }}
    </DataBlock>
  );
}
