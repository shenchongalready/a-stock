import { Card, CardBody, SectionHeader } from "@/components/data/Card";
import { ConfidenceMeter } from "@/components/data/ConfidenceMeter";
import { SourceBadge } from "@/components/data/SourceBadge";
import { StatCell } from "@/components/data/StatCell";
import { SuperChart } from "@/components/charts/SuperChartLazy";
import type { LinePoint } from "@/components/charts/SuperChart";
import { EmptyState } from "@/components/ui/DataBlock";
import { Num } from "@/components/ui/Num";
import type { ShadowAccount } from "@/api/schemas/decision";
import type { QuantBacktestRunLookup } from "@/api/schemas/quant";
import { dayTime } from "@/lib/chartTime";
import { toRatio } from "@/lib/semantics";

const META: Record<string, { label: string; kind: "ratio" | "plain" }> = {
  total_return: { label: "总收益", kind: "ratio" }, annual_return: { label: "年化", kind: "ratio" },
  sharpe: { label: "夏普", kind: "plain" }, win_rate: { label: "胜率", kind: "ratio" },
  max_drawdown: { label: "最大回撤", kind: "ratio" },
};

function ShadowStrategyCard({ data }: { data: ShadowAccount }) {
  const strategy = data.inferred_strategy;
  const rules = strategy?.rules?.length ? strategy.rules : data.rules;
  return (
    <Card>
      <SectionHeader title={`反推隐含策略${strategy?.name ? ` · ${strategy.name}` : ""}`} meta={<SourceBadge label="影子账户 A5" endpoint="/shadow-account/{id}" />} />
      <CardBody className="flex flex-col gap-sp-3">
        {strategy?.summary ? <p className="text-xs text-secondary">{strategy.summary}</p> : null}
        {rules.map((rule, index) => (
          <div key={index} className="flex flex-col gap-sp-1 rounded-card bg-sunken p-sp-3">
            <span className="text-sm text-primary">{rule.rule ?? rule.description ?? rule.type ?? "—"}</span>
            <ConfidenceMeter value={toRatio(rule.confidence)} />
            {rule.evidence ? <p className="text-[11px] text-meta">{rule.evidence}</p> : null}
          </div>
        ))}
      </CardBody>
    </Card>
  );
}

function ShadowEquityCard({ run }: { run?: QuantBacktestRunLookup }) {
  const equity = run?.equity_curve?.length ? run.equity_curve : run?.equity ?? [];
  const line: LinePoint[] = equity.filter((point) => point.equity != null).map((point) => ({ time: dayTime(point.date), value: point.equity as number }));
  return (
    <Card>
      <SectionHeader title="净值 · 影子组合" />
      <CardBody>
        {line.length > 0 ? <SuperChart kind="line" line={line} height={260} source={<SourceBadge label="影子回测净值" endpoint="/quant/backtest/runs/{id}" />} /> : <EmptyState title="影子净值待回" description="影子回测 run 净值加载中或暂无。" />}
        <p className="mt-sp-2 text-[11px] text-meta">实际账户净值曲线后端暂无 → 对比见下方指标 Δ,不伪造实际净值线。</p>
      </CardBody>
    </Card>
  );
}

function ShadowComparison({ data }: { data: ShadowAccount }) {
  const entries = Object.keys(data.actual_vs_shadow ?? {}).length
    ? Object.entries(data.actual_vs_shadow ?? {}).map(([key, value]) => ({ key, label: META[key]?.label ?? key, kind: META[key]?.kind ?? "plain", ...value }))
    : data.compare.map((row) => ({ key: row.key ?? "", label: row.label ?? row.key ?? "—", kind: META[row.key ?? ""]?.kind ?? "plain", actual: row.actual, shadow: row.shadow, delta: row.delta }));
  if (entries.length === 0) return null;
  return (
    <Card>
      <SectionHeader title="实际 vs 影子 · 指标对比" />
      <CardBody className="grid grid-cols-2 gap-sp-4 sm:grid-cols-4">
        {entries.map((entry) => <StatCell key={entry.key} label={entry.label} value={<span className="flex flex-col">
          <Num value={entry.actual ?? null} kind={entry.kind === "ratio" ? "pct" : "plain"} pctMode={entry.kind === "ratio" ? "ratio" : undefined} digits={2} signed={false} className="text-sm" />
          <span className="text-[11px] text-meta">影子 <Num value={entry.shadow ?? null} kind={entry.kind === "ratio" ? "pct" : "plain"} pctMode={entry.kind === "ratio" ? "ratio" : undefined} digits={2} signed={false} className="text-[11px]" /> · Δ <Num value={entry.delta ?? null} kind={entry.kind === "ratio" ? "pct" : "plain"} pctMode={entry.kind === "ratio" ? "ratio" : undefined} digits={2} tone="auto" className="text-[11px]" /></span>
        </span>} />)}
      </CardBody>
    </Card>
  );
}

export function DecisionShadowResult({ data, run }: { data: ShadowAccount; run?: QuantBacktestRunLookup }) {
  return <div className="flex flex-col gap-sp-3">
    <div className="grid grid-cols-1 gap-sp-3 lg:grid-cols-[1fr_1.4fr]"><ShadowStrategyCard data={data} /><ShadowEquityCard run={run} /></div>
    <ShadowComparison data={data} />
  </div>;
}
