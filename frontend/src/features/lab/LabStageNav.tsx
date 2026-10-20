import { StageNav } from "@/components/data/StageNav";

/** 研究中心 8 区块(序号 + 主标签 + 子标签),锚点滚动到对应区块。顺序对齐设计 .dc 684–1047。 */
export const LAB_STAGES = [
  { id: "sec-library", no: "①", main: "研报库", sub: "研判全文" },
  { id: "sec-recs", no: "②", main: "建议追踪", sub: "建议→评估→胜率" },
  { id: "sec-runs", no: "③", main: "研究运行", sub: "发起 · 任务" },
  { id: "sec-conclusions", no: "④", main: "研究结论", sub: "因子 · 事件" },
  { id: "sec-readiness", no: "⑤", main: "报告就绪", sub: "缺口体检" },
  { id: "sec-factors", no: "⑥", main: "因子 Zoo", sub: "IC · 护栏" },
  { id: "sec-backtest", no: "⑦", main: "回测验证", sub: "三重验证" },
  { id: "sec-regime", no: "⑧", main: "市场状态", sub: "风格 · 方向" },
];

/** labStageNav(批8 IA,同决策):T1 参数化收编 → 共享 <StageNav>(行为不变)。 */
export function LabStageNav() {
  return <StageNav stages={LAB_STAGES} />;
}
