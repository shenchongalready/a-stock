import { Card, SectionHeader, CardBody } from "@/components/data/Card";
import { DataBlock, EmptyState } from "@/components/ui/DataBlock";
import { SuperChart } from "@/components/charts/SuperChartLazy";
import type { LinePoint } from "@/components/charts/SuperChart";
import { SourceBadge } from "@/components/data/SourceBadge";
import { usePortfolioBacktest } from "@/api/hooks/portfolio";
import type { Backtest } from "@/api/schemas/portfolio";
import { dayTime } from "@/lib/chartTime";
import { indexName } from "@/lib/indexName";


/**
 * pfBench(PAGESPEC §4 `.dc 1240`,批4):对标 vs 基准。/benchmark 端点 404 → 用 `backtest.benchmark` 子对象。
 * 本次后端 benchmark.equity 为空 → 诚实降级「基准数据暂无」、不伪造对标线。
 */
export function PortfolioBenchmark({ accountId }: { accountId?: string }) {
  const q = usePortfolioBacktest(accountId ? { account_id: accountId, benchmark: "000300.SH" } : { benchmark: "000300.SH" });
  // R1-05/FE-QA-BENCHNAME:后端补 name 优先 → 现走 ts_code 前端自解人读名 → 最终兜底后端默认基准。
  const benchName = q.data?.benchmark?.name ?? indexName(q.data?.benchmark?.ts_code) ?? "沪深300";
  return (
    <Card>
      <SectionHeader title={`对标 · vs ${benchName}`} meta={<SourceBadge label="对标(回测内基准)" endpoint="/analytics/portfolio/backtest#benchmark" />} />
      <CardBody>
        <DataBlock
          query={q}
          isEmpty={(d: Backtest) => d.equity.length === 0}
          empty={<EmptyState title="暂无回测净值" description="组合回测净值暂无,对标无从计算。" />}
          errorMessage="对标读取失败"
        >
          {(d) => {
            const pf: LinePoint[] = d.equity.filter((p) => p.value != null).map((p) => ({ time: dayTime(p.date), value: p.value as number }));
            const bench = d.benchmark?.equity ?? [];
            const benchLine: LinePoint[] = bench.filter((p) => p.value != null).map((p) => ({ time: dayTime(p.date), value: p.value as number }));
            return (
              <div className="flex flex-col gap-sp-2">
                <div className="flex items-center gap-sp-4 text-[11px] text-meta">
                  <span className="flex items-center gap-sp-1"><span className="inline-block h-1.5 w-3 rounded-chip bg-primary" /> 组合净值</span>
                  <span className="flex items-center gap-sp-1"><span className="inline-block h-1.5 w-3 rounded-chip bg-info" /> {benchName}</span>
                </div>
                <SuperChart kind="line" line={pf} avgLine={benchLine.length ? benchLine : undefined} height={300} source={<SourceBadge label="回测净值" />} />
                {benchLine.length === 0 ? (
                  <p className="text-[11px] text-meta">基准数据暂无({d.benchmark?.note ?? "benchmark data unavailable"})→ 仅显组合净值,不伪造对标线。</p>
                ) : null}
              </div>
            );
          }}
        </DataBlock>
      </CardBody>
    </Card>
  );
}
