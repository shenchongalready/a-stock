import { Card, SectionHeader, CardBody } from "@/components/data/Card";
import { StatCell } from "@/components/data/StatCell";
import { DataBlock, EmptyState } from "@/components/ui/DataBlock";
import { SuperChart } from "@/components/charts/SuperChartLazy";
import type { LinePoint } from "@/components/charts/SuperChart";
import { Num } from "@/components/ui/Num";
import { SourceBadge } from "@/components/data/SourceBadge";
import { usePortfolioBacktest } from "@/api/hooks/portfolio";
import type { Backtest } from "@/api/schemas/portfolio";
import { dayTime } from "@/lib/chartTime";


/** pfBacktest(PAGESPEC §4 `.dc 1260`):回测指标 5 格 + 净值曲线。 */
export function PortfolioBacktest({ accountId }: { accountId?: string }) {
  const q = usePortfolioBacktest(accountId ? { account_id: accountId } : undefined);
  return (
    <DataBlock
      query={q}
      isEmpty={(d: Backtest) => d.available === false || (d.metrics.length === 0 && d.equity.length === 0)}
      empty={<EmptyState title="回测待接入" description="组合回测端点未回前不伪造净值/指标。" />}
      errorMessage="回测读取失败"
    >
      {(d) => {
        const equity: LinePoint[] = d.equity.filter((p) => p.value != null).map((p) => ({ time: dayTime(p.date), value: p.value as number }));
        return (
          <div className="flex flex-col gap-sp-3">
            <Card>
              <CardBody className="grid grid-cols-2 gap-sp-4 sm:grid-cols-3 lg:grid-cols-5">
                {d.metrics.slice(0, 5).map((mt, i) => (
                  <StatCell
                    key={mt.key ?? i}
                    label={mt.label ?? mt.key ?? "—"}
                    value={<Num value={mt.value ?? null} kind={mt.unit === "%" ? "pct" : "plain"} pctMode={mt.unit === "%" ? "percent" : undefined} tone={/收益|超额|sharpe|夏普/i.test(mt.label ?? "") ? "auto" : "none"} />}
                  />
                ))}
              </CardBody>
            </Card>
            <Card>
              <SectionHeader title="净值曲线" meta={<SourceBadge label="回测" endpoint="/analytics/portfolio/backtest" />} />
              <CardBody>
                <SuperChart kind="line" line={equity} height={280} source={<SourceBadge label="回测净值" />} />
              </CardBody>
            </Card>
          </div>
        );
      }}
    </DataBlock>
  );
}
