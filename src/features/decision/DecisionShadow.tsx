import { DataBlock, EmptyState } from "@/components/ui/DataBlock";
import { useShadowAnalysisFlow, useShadowAccountById } from "@/api/hooks/decision";
import { useBacktestRun } from "@/api/hooks/quant";
import type { ShadowAccount } from "@/api/schemas/decision";
import { ShadowUploadEntry } from "./ShadowUploadEntry";
import { DecisionShadowResult } from "./DecisionShadowResult";

/** decShadow(PAGESPEC §3 `.dc 603`,批7 Codex 核):反推 inferred_strategy + actual_vs_shadow 对比格 + 影子净值(实际净值后端无→诚实标注)。 */
export function DecisionShadow() {
  // MSW-MIRROR-R2 ③:异步 task 流(POST→task.id→轮询 /tasks/{id}→result.shadow_account_id)——
  // 旧「POST 直返 id」为臆造契约,真环境恒空态。
  const flow = useShadowAnalysisFlow();
  const id = flow.shadowId ?? undefined;
  const q = useShadowAccountById(id);
  // 影子净值 ← shadow_backtest_run_id → /quant/backtest/runs/{id}.equity(额外请求);实际账户净值后端无。
  const runId = q.data?.shadow_backtest_run_id;
  const run = useBacktestRun(typeof runId === "string" || typeof runId === "number" ? runId : undefined);

  if (id == null) {
    return (
      <ShadowUploadEntry
        running={flow.running}
        failed={flow.failed}
        timedOut={flow.timedOut}
        errorSummary={flow.errorSummary}
        conflict={flow.conflict}
        onUpload={flow.start}
        onContinueTask={flow.continueTask}
      />
    );
  }

  return (
    <DataBlock
      query={q} skeletonHeight={500}
      isEmpty={(d: ShadowAccount) => d.available === false || (!d.inferred_strategy && !d.actual_vs_shadow && d.rules.length === 0)}
      empty={<EmptyState title="影子账户暂无结果" description="分析已发起,反推结果生成后在此展示;稍后刷新查看。" />}
      errorMessage="影子账户读取失败"
    >
      {(data) => <DecisionShadowResult data={data} run={run.data} />}
    </DataBlock>
  );
}
