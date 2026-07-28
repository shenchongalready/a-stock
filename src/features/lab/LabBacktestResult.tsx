import { Badge } from "@/components/ui/Badge";
import { Card, CardBody, SectionHeader } from "@/components/data/Card";
import { Num } from "@/components/ui/Num";
import { SourceBadge } from "@/components/data/SourceBadge";
import { StatCell } from "@/components/data/StatCell";
import { SuperChart } from "@/components/charts/SuperChartLazy";
import type { LinePoint } from "@/components/charts/SuperChart";
import type { QuantBacktestRunLookup } from "@/api/schemas/quant";
import { dayTime } from "@/lib/chartTime";

const r3 = (value?: number | null) => (value == null ? null : Math.round(value * 1000) / 1000);
const toPct = (value?: number | null) => (value == null ? null : Math.abs(value) <= 1 ? value * 100 : value);

function ValidationCard({ title, metric, verdict, pass, sub }: { title: string; metric: string; verdict: string | null; pass: boolean | null; sub: string }) {
  return (
    <Card>
      <CardBody className="flex flex-col gap-sp-2">
        <div className="flex items-center justify-between">
          <span className="text-sm font-semibold text-primary">{title}</span>
          {verdict ? <Badge tone={pass ? "bull" : "bear"}>{verdict}</Badge> : <Badge tone="neutral">待计算</Badge>}
        </div>
        <span className="num text-2xl font-semibold tabular-nums text-primary">{metric}</span>
        <p className="text-[11px] leading-relaxed text-meta">{sub}</p>
      </CardBody>
    </Card>
  );
}

function WalkForwardBars({ wf }: { wf: NonNullable<QuantBacktestRunLookup["walk_forward"]> }) {
  const windows = wf.windows ?? [];
  const profitable = windows.filter((window) => (window.return ?? 0) > 0).length;
  const consistency = wf.consistency_rate ?? wf.consistency ?? null;
  const maxAbs = Math.max(1, ...windows.map((window) => Math.abs(toPct(window.return) ?? 0)));
  return (
    <Card>
      <SectionHeader title="Walk-Forward 滚动窗口一致性" meta={<span className="text-xs text-meta">{windows.length} 段中 {profitable} 段收益为正{consistency != null ? ` · 一致性 ${r3(consistency)}` : ""}</span>} />
      <CardBody>
        {windows.length > 0 ? (
          <div className="grid items-end gap-sp-3" style={{ gridTemplateColumns: `repeat(${windows.length}, minmax(0, 1fr))`, height: 132 }}>
            {windows.map((window, index) => {
              const pct = toPct(window.return);
              const up = (window.return ?? 0) >= 0;
              const height = Math.min(100, (Math.abs(pct ?? 0) / maxAbs) * 88 + 8);
              return (
                <div key={index} className="flex h-full flex-col items-center justify-end gap-sp-2">
                  <span className="num text-xs font-semibold tabular-nums" style={{ color: up ? "var(--bull)" : "var(--bear)" }}><Num value={pct} kind="pct" pctMode="percent" tone="auto" /></span>
                  <div className="flex w-full flex-1 items-end"><div className="w-full rounded-t-btn" style={{ height: `${height}%`, background: up ? "var(--bull)" : "var(--bear)", opacity: 0.85 }} /></div>
                  <span className="num text-[10px] text-meta">{window.idx ?? `W${index + 1}`} · {r3(window.sharpe) ?? "—"}</span>
                </div>
              );
            })}
          </div>
        ) : <p className="py-sp-3 text-xs text-meta">Walk-Forward 窗口数据待回,不伪造。</p>}
      </CardBody>
    </Card>
  );
}

function BacktestOverview({ run, line }: { run: QuantBacktestRunLookup; line: LinePoint[] }) {
  const metrics = [
    { key: "总收益", value: toPct(run.total_return), kind: "pct" as const, tone: true, signed: true },
    { key: "年化", value: toPct(run.annual_return), kind: "pct" as const, tone: true, signed: true },
    { key: "夏普", value: run.sharpe, kind: "plain" as const, tone: false, signed: false },
    { key: "最大回撤", value: toPct(run.max_drawdown), kind: "pct" as const, tone: true, signed: true },
    { key: "胜率", value: toPct(run.win_rate), kind: "pct" as const, tone: false, signed: false },
    { key: "末净值", value: run.final_equity, kind: "plain" as const, tone: false, signed: false },
  ];
  return (
    <div className="grid grid-cols-1 gap-sp-3 lg:grid-cols-[1.4fr_1fr]">
      <Card>
        <SectionHeader title="策略净值曲线" meta={<SourceBadge label="回测净值" endpoint="/quant/backtest/runs" />} />
        <CardBody>
          <SuperChart kind="line" line={line} height={260} source={<SourceBadge label="回测净值" />} />
          <p className="mt-sp-2 text-[11px] text-meta">Bootstrap 为夏普标量区间(见下方卡),后端无逐日带 → 只画净值线、不伪造置信带阴影。</p>
        </CardBody>
      </Card>
      <Card>
        <SectionHeader title="绩效指标" />
        <CardBody className="grid grid-cols-3 gap-px overflow-hidden rounded-card">
          {metrics.map((metric) => (
            <div key={metric.key} className="bg-surface p-sp-3">
              <div className="text-[11px] text-meta">{metric.key}</div>
              <Num value={metric.value ?? null} kind={metric.kind} pctMode="percent" signed={metric.signed} tone={metric.tone ? "auto" : undefined} digits={2} className="mt-sp-1 block text-lg font-semibold" />
            </div>
          ))}
        </CardBody>
      </Card>
    </div>
  );
}

function BacktestValidation({ run }: { run: QuantBacktestRunLookup }) {
  const monteCarlo = run.monte_carlo ?? null;
  const pValue = monteCarlo && typeof monteCarlo.p_value === "number" ? monteCarlo.p_value : null;
  const percentile = monteCarlo && typeof monteCarlo.percentile === "number" ? monteCarlo.percentile : null;
  const ci = run.bootstrap_sharpe_ci ?? run.sharpe_ci ?? null;
  const windows = run.walk_forward?.windows ?? [];
  const profitable = windows.filter((window) => (window.return ?? 0) > 0).length;
  const ratio = run.walk_forward?.consistency_rate ?? run.walk_forward?.consistency ?? null;
  return (
    <>
      <div className="grid grid-cols-1 gap-sp-3 sm:grid-cols-3">
        <ValidationCard title="蒙特卡洛检验" metric={pValue != null ? `p = ${r3(pValue)}` : "—"} verdict={pValue != null ? (pValue < 0.05 ? "显著" : "不显著") : null} pass={pValue != null ? pValue < 0.05 : null} sub={percentile != null ? `随机重排,策略夏普位于 ${r3(percentile)}% 分位。` : "随机重排检验;p 值待回。"} />
        <ValidationCard title="Bootstrap 夏普 CI" metric={ci?.lower != null && ci.upper != null ? `[${r3(ci.lower)}, ${r3(ci.upper)}]` : "—"} verdict={ci?.lower != null ? (ci.lower > 0 ? "稳健" : "不稳健") : null} pass={ci?.lower != null ? ci.lower > 0 : null} sub={ci?.lower != null && ci.lower > 0 ? "95% 置信区间不含 0,夏普非偶然。" : "95% Bootstrap 置信区间;待回。"} />
        <ValidationCard title="Walk-Forward 一致性" metric={ratio != null ? r3(ratio)!.toString() : "—"} verdict={ratio != null ? (ratio >= 0.6 ? "一致" : "不一致") : null} pass={ratio != null ? ratio >= 0.6 : null} sub={windows.length ? `${windows.length} 段滚动窗口,${profitable} 段收益为正；一致性 = 正收益窗口占比。` : "一致性 = 正收益窗口占比；窗口待回。"} />
      </div>
      {run.walk_forward ? <WalkForwardBars wf={run.walk_forward} /> : null}
    </>
  );
}

export function LabBacktestResult({ run }: { run: QuantBacktestRunLookup }) {
  const equity = run.equity_curve?.length ? run.equity_curve : run.equity;
  const line: LinePoint[] = equity.filter((point) => point.equity != null).map((point) => ({ time: dayTime(point.date), value: point.equity as number }));
  return (
    <div className="flex flex-col gap-sp-3">
      <BacktestOverview run={run} line={line} />
      <BacktestValidation run={run} />
      <Card>
        <CardBody className="grid grid-cols-2 gap-sp-4 sm:grid-cols-4">
          <StatCell label="末净值" value={<Num value={run.final_equity ?? line.at(-1)?.value ?? null} kind="plain" digits={3} />} />
          <StatCell label="夏普" value={<Num value={run.sharpe ?? null} kind="plain" digits={2} />} />
          <StatCell label="样本点" value={<Num value={equity.length} kind="int" />} />
          <StatCell label="状态" value={<span className="text-sm text-primary">{run.status ?? "—"}</span>} />
        </CardBody>
      </Card>
    </div>
  );
}
