import { ConfirmSimulateResultView, journalWriteGate } from "./ConfirmSimulateResult";
import { Button } from "@/components/ui/Button";
import { confirmSimulateSchema } from "@/api/schemas/decision";
import { confirmSimulateOkFixture, confirmSimulateWarnFixture } from "@/api/msw/decision-fixtures";

const ok = confirmSimulateSchema.parse(confirmSimulateOkFixture);
const warn = confirmSimulateSchema.parse(confirmSimulateWarnFixture);
const block = confirmSimulateSchema.parse({
  ...confirmSimulateWarnFixture,
  verdict: "block",
  checks: [
    { key: "symbol_tradable", label: "标的可交易", status: "fail", message: "标的停牌中,不可交易" },
    { key: "price_sanity", label: "价格合理性", status: "warn", message: "委托价偏离现价 6.2%" },
    { key: "plan_completeness", label: "计划完整性", status: "pass", message: "字段齐全" },
  ],
});

/** K-6 模拟校验面三 verdict 态(ok 全 pass / warn 带局部 null「—」兜底 / block 含 fail)。 */
export const SimulateVerdicts = () => (
  <div className="flex w-[420px] flex-col gap-sp-5 rounded-card border border-line bg-card p-sp-4">
    <ConfirmSimulateResultView result={ok} />
    <ConfirmSimulateResultView result={warn} />
    <ConfirmSimulateResultView result={block} />
  </div>
);

/** 「写入决策日志」两态(共享 journalWriteGate,与 Dialog 同一份逻辑):非 block 可点 / block 禁用。 */
export const WriteGateStates = () => {
  const enabled = journalWriteGate(ok);
  const blocked = journalWriteGate(block);
  return (
    <div className="flex w-[420px] flex-col gap-sp-3 rounded-card border border-line bg-card p-sp-4">
      <div className="flex items-center gap-sp-3">
        <span className="w-32 text-xs text-secondary">verdict=ok → 可点</span>
        <Button variant="primary" size="sm" disabled={enabled.disabled} title={enabled.title}>写入决策日志</Button>
      </div>
      <div className="flex items-center gap-sp-3">
        <span className="w-32 text-xs text-secondary">verdict=block → 禁用</span>
        <Button variant="primary" size="sm" disabled={blocked.disabled} title={blocked.title}>写入决策日志</Button>
      </div>
    </div>
  );
};
