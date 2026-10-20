import { Card, SectionHeader, CardBody } from "@/components/data/Card";
import { StatCell } from "@/components/data/StatCell";
import { DataBlock, EmptyState } from "@/components/ui/DataBlock";
import { Num } from "@/components/ui/Num";
import { SourceBadge } from "@/components/data/SourceBadge";
import { useOpsDashboard } from "@/api/hooks/ops";
import type { OpsDashboard } from "@/api/schemas/ops";
import { StatusLight } from "./opsStatus";

/**
 * MSW-MIRROR ①消费者修:真 dashboard 顶层组件块(tushare/tasks/worker/sync/market)是**数据聚合对象、
 * 无 status/healthy 字段**——旧组件灯读顶层块在真环境 8 灯全「未知」。健康判定权威源 =
 * `system_health.signals` 六子系统(后端聚合)+ 顶层 data_quality_gate.status + cache_runtime.available
 * + tushare.configured;前端只搬运后端状态、不自造健康判定。
 */
const pick = (obj: unknown, path: string[]): unknown => path.reduce<unknown>((acc, k) => (acc && typeof acc === "object" ? (acc as Record<string, unknown>)[k] : undefined), obj);
const COMPONENTS: { key: string; label: string; get: (d: OpsDashboard) => unknown }[] = [
  { key: "source_health", label: "数据源健康", get: (d) => pick(d.system_health, ["signals", "source_health"]) },
  { key: "worker", label: "Dramatiq Worker", get: (d) => pick(d.system_health, ["signals", "worker"]) },
  { key: "tasks", label: "任务队列", get: (d) => pick(d.system_health, ["signals", "tasks"]) },
  { key: "scheduler", label: "调度器", get: (d) => pick(d.system_health, ["signals", "scheduler"]) },
  { key: "data_quality", label: "数据质量门", get: (d) => d.data_quality_gate },
  { key: "llm_cost", label: "LLM 成本", get: (d) => pick(d.system_health, ["signals", "llm_cost"]) },
  { key: "cache", label: "缓存运行时", get: (d) => d.cache_runtime },
  { key: "tushare", label: "Tushare 配置", get: (d) => d.tushare },
];

function compStatus(c: unknown): string | undefined {
  if (!c || typeof c !== "object") return undefined;
  const o = c as Record<string, unknown>;
  if (typeof o.status === "string") return o.status;
  if (typeof o.healthy === "boolean") return o.healthy ? "正常" : "异常";
  if (typeof o.available === "boolean") return o.available ? "OK" : "CRITICAL"; // cache_runtime.available
  if (typeof o.configured === "boolean") return o.configured ? "OK" : "WARN"; // tushare.configured(配置态非健康态)
  return undefined;
}

function opsHealthModel(d: OpsDashboard) {
  const systemHealth = d.system_health;
  const overall = typeof systemHealth === "string" ? systemHealth : systemHealth?.status ?? "正常";
  const reasons = typeof systemHealth === "object" && systemHealth ? systemHealth.reasons ?? [] : [];
  const signals = typeof systemHealth === "object" && systemHealth ? systemHealth.signals ?? {} : {};
  const rows = COMPONENTS.filter((component) => component.get(d) != null);
  const numberValue = (value: unknown) => typeof value === "number" ? value : null;
  const llmCost = d.llm_cost as { today?: { cost_est?: number | null; call_count?: number | null; budget_exceeded_count?: number | null } } | null | undefined;
  return {
    overall, reasons, signals, rows, numberValue, today: llmCost?.today,
    failureRate: pick(signals, ["tasks", "failures", "failure_rate"]),
    queuedTotal: pick(signals, ["worker", "task_queue", "queued_total"]),
    staleCount: pick(signals, ["data_quality", "stale_count"]),
    schedErrors: pick(signals, ["scheduler", "recent_error_count"]),
  };
}

/** 健康(PAGESPEC §8 · 批9):WARN 摘要(system_health status/reasons/signals)+ 组件灯 4 列 + LLM 成本卡。 */
export function OpsHealth() {
  const q = useOpsDashboard();
  return (
    <DataBlock query={q} skeletonHeight={480} isEmpty={(d: OpsDashboard) => COMPONENTS.every((c) => c.get(d) == null) && d.system_health == null} empty={<EmptyState title="暂无健康数据" />} errorMessage="健康总览读取失败">
      {(d) => {
        const { overall, reasons, signals, rows, numberValue, today, failureRate, queuedTotal, staleCount, schedErrors } = opsHealthModel(d);
        return (
          <div className="flex flex-col gap-sp-3">
            <Card tone="dark" elev={2} className="shadow-elev-focus">
              <SectionHeader title={<span className="text-on-dark">系统健康</span>} meta={<SourceBadge label="运维总览" endpoint="/admin/ops/dashboard" className="text-on-dark-3" />} />
              <CardBody className="flex flex-col gap-sp-3">
                <div className="flex flex-wrap items-center gap-sp-4">
                  <span className="text-lg font-semibold"><StatusLight status={overall} onDark /></span>
                  {d.generated_at ? <span className="num text-xs text-on-dark-3">{d.generated_at}</span> : null}
                  {d.window_hours != null ? <span className="text-xs text-on-dark-3">窗口 {d.window_hours}h</span> : null}
                </div>
                {/* WARN/CRITICAL 原因(system_health.reasons)。 */}
                {reasons.length > 0 ? (
                  <ul className="flex flex-col gap-sp-1">
                    {reasons.map((r, i) => (
                      <li key={i} className="flex items-start gap-sp-2 text-xs text-on-dark-2"><span className="text-warn">•</span>{r}</li>
                    ))}
                  </ul>
                ) : null}
                {Object.keys(signals).length > 0 ? (
                  <div className="grid grid-cols-2 gap-sp-3 sm:grid-cols-4">
                    <StatCell onDark label="任务失败率" value={<Num value={numberValue(failureRate)} kind="pct" pctMode="ratio" signed={false} className="text-on-dark" />} />
                    <StatCell onDark label="队列深度" value={<Num value={numberValue(queuedTotal)} kind="int" className="text-on-dark" />} />
                    <StatCell onDark label="数据滞后集" value={<Num value={numberValue(staleCount)} kind="int" className="text-on-dark" />} />
                    <StatCell onDark label="调度错误 24h" value={<Num value={numberValue(schedErrors)} kind="int" className="text-on-dark" />} />
                  </div>
                ) : null}
              </CardBody>
            </Card>

            <div className="grid grid-cols-1 gap-sp-3 lg:grid-cols-[2fr_1fr]">
              <Card>
                <SectionHeader title="组件健康" />
                <CardBody>
                  {rows.length > 0 ? (
                    <ul className="grid grid-cols-2 gap-sp-2 sm:grid-cols-4">
                      {rows.map((c) => (
                        <li key={c.key} className="flex flex-col gap-sp-1 rounded-card bg-sunken px-sp-3 py-sp-2">
                          <span className="truncate text-xs text-meta">{c.label}</span>
                          <StatusLight status={compStatus(c.get(d))} />
                        </li>
                      ))}
                    </ul>
                  ) : (
                    <p className="text-xs text-meta">无组件明细</p>
                  )}
                </CardBody>
              </Card>
              <Card>
                <SectionHeader title="LLM 成本 · 今日" meta={<SourceBadge label="成本" endpoint="llm_cost.today" />} />
                <CardBody className="grid grid-cols-3 gap-sp-3">
                  <StatCell label="预估成本 ($)" value={<Num value={today?.cost_est ?? null} kind="plain" digits={2} />} />
                  <StatCell label="调用次数" value={<Num value={today?.call_count ?? null} kind="int" />} />
                  <StatCell label="超预算" value={<Num value={today?.budget_exceeded_count ?? null} kind="int" tone={today?.budget_exceeded_count ? "bull" : undefined} sig />} />
                </CardBody>
              </Card>
            </div>
          </div>
        );
      }}
    </DataBlock>
  );
}
