import { useState } from "react";
import { Play } from "lucide-react";
import { Card, SectionHeader, CardBody } from "@/components/data/Card";
import { DataBlock, EmptyState } from "@/components/ui/DataBlock";
import { Num } from "@/components/ui/Num";
import { Button } from "@/components/ui/Button";
import { SourceBadge } from "@/components/data/SourceBadge";
import { AsyncTaskConflictNotice } from "@/components/data/AsyncTaskConflictNotice";
import { Field, Input } from "@/components/ui/Input";
import { useCreateBacktest, useBacktestRun, useBacktestRuns } from "@/api/hooks/quant";
import { LabBacktestResult } from "./LabBacktestResult";

const toPct = (value?: number | null) => (value == null ? null : Math.abs(value) <= 1 ? value * 100 : value);

/** FE-CONSUME-001 a:回测历史列表(`GET /quant/backtest/runs`·仅 completed)→ 点行走详情。 */
function BacktestHistory({ onOpen }: { onOpen: (id: string | number) => void }) {
  const list = useBacktestRuns({ status: "completed", limit: 20 });
  return (
    <Card>
      <SectionHeader title="回测历史" meta={<SourceBadge label="回测列表" endpoint="/quant/backtest/runs" />} />
      <CardBody className="py-sp-1">
        <DataBlock query={list} isEmpty={(data) => data.rows.length === 0} empty={<EmptyState title="暂无历史回测" description="仅持久化成功(completed)回测;在飞/失败见任务运行。" />} errorMessage="回测历史读取失败">
          {(data) => (
            <ul className="flex flex-col divide-y divide-hairline">
              {data.rows.map((row, index) => (
                <li key={`${row.run_id ?? "run"}-${index}`}>
                  <button type="button" disabled={row.run_id == null} onClick={() => row.run_id != null && onOpen(row.run_id)} className="flex w-full items-center gap-sp-3 py-sp-2 text-left transition-opacity hover:opacity-75 disabled:cursor-default">
                    <span className="flex min-w-0 flex-1 flex-col">
                      <span className="truncate text-sm text-primary">{row.strategy ?? "回测"}{row.ts_code ? ` · ${row.ts_code}` : ""}</span>
                      <span className="num whitespace-nowrap text-[11px] text-meta" title={`${row.run_at ?? row.start_date ?? "—"}${row.samples != null ? ` · ${row.samples} 样本` : ""}`}>{row.run_at ?? row.start_date ?? "—"}{row.samples != null ? ` · ${row.samples} 样本` : ""}</span>
                    </span>
                    <Num value={toPct(row.total_return)} kind="pct" pctMode="percent" tone="auto" className="w-16 text-right text-sm" />
                    <span className="w-12 text-right text-[11px] text-meta">夏普 <Num value={row.sharpe ?? null} kind="plain" digits={2} className="text-[11px]" /></span>
                  </button>
                </li>
              ))}
            </ul>
          )}
        </DataBlock>
      </CardBody>
    </Card>
  );
}

/** Lab 回测:真请求派发 → task 轮询 → 嵌套 run 详情;历史 run 仍可直接打开。 */
export function LabBacktest({ pollMs = 2000 }: { pollMs?: number } = {}) {
  const create = useCreateBacktest(pollMs);
  const [selectedRunId, setSelectedRunId] = useState<string | number>();
  const [symbols, setSymbols] = useState("");
  const createdRunId = create.done ? create.taskId ?? undefined : undefined;
  const runId = selectedRunId ?? createdRunId;
  const run = useBacktestRun(runId);
  const tsCodes = Array.from(new Set(symbols.split(/[\s,，;；]+/).map((code) => code.trim().toUpperCase()).filter(Boolean)));
  const onCreate = () => {
    if (tsCodes.length === 0) return;
    setSelectedRunId(undefined);
    create.reset();
    create.mutate({ strategy: "ma_cross_long_only", ts_codes: tsCodes });
  };

  if (runId != null) {
    return (
      <DataBlock query={run} errorMessage="回测读取失败">
        {(data) => data.kind === "task"
          ? <EmptyState title="回测计算中" description="任务运行中,完成后回填净值与三重验证。" />
          : <LabBacktestResult run={data} />}
      </DataBlock>
    );
  }

  return (
    <div className="flex flex-col gap-sp-3">
      <AsyncTaskConflictNotice conflict={create.conflict} />
      <EmptyState
        kind="action"
        title={create.failed ? "回测任务失败" : create.running ? "回测计算中" : "发起回测"}
        description={create.failed ? `任务未完成${create.errorSummary ? `:${create.errorSummary}` : ""},可核对标的后重试。` : create.running ? "任务已派发,正在轮询计算状态;完成后自动读取回测结果。" : "填写标的后异步回测 → 取净值 + 三重验证(蒙特卡洛 / Bootstrap CI / Walk-Forward)。"}
        action={(
          <div className="flex w-[min(24rem,80vw)] flex-col gap-sp-2">
            <Field label="标的代码">
              <Input value={symbols} onChange={(event) => setSymbols(event.target.value)} placeholder="600519.SH, 000001.SZ" className="num" disabled={create.running} />
            </Field>
            <Button variant="primary" size="sm" disabled={create.running || tsCodes.length === 0} onClick={onCreate}>
              <Play size={14} aria-hidden /> {create.running ? "计算中…" : create.failed ? "重试回测" : "发起回测"}
            </Button>
          </div>
        )}
      />
      <BacktestHistory onOpen={setSelectedRunId} />
    </div>
  );
}
