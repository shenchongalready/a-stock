import { StageNav } from "@/components/data/StageNav";

/** 闭环阶段(序号 + 主标签 + 子标签),锚点滚动到对应区块。 */
export const DECISION_STAGES = [
  { id: "sec-cards", no: "①", main: "决策卡", sub: "立计划" },
  { id: "sec-journal", no: "②", main: "决策日志", sub: "执行 · 复盘" },
  { id: "sec-alerts", no: "③", main: "埋伏 / 预警", sub: "监控" },
  { id: "sec-bias", no: "④", main: "行为偏差", sub: "纠偏" },
  { id: "sec-shadow", no: "⑤", main: "影子账户", sub: "对照" },
];

/** decStages(PAGESPEC §3,批7 IA):T1 参数化收编 → 共享 <StageNav>(行为不变)。 */
export function DecisionStageNav() {
  return <StageNav stages={DECISION_STAGES} />;
}
