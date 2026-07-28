import { StageNav } from "@/components/data/StageNav";

/** 运维 8 section(序号 + 主标签 + 子标签),锚点滚动到对应区块。 */
export const OPS_STAGES = [
  { id: "sec-health", no: "①", main: "健康", sub: "总览 · 成本" },
  { id: "sec-sync", no: "②", main: "数据同步", sub: "策略 · 覆盖" },
  { id: "sec-scheduler", no: "③", main: "调度", sub: "作业 · 运行" },
  { id: "sec-notifications", no: "④", main: "通知", sub: "渠道 · 记录" },
  { id: "sec-instruments", no: "⑤", main: "标的", sub: "主数据" },
  { id: "sec-audit", no: "⑥", main: "审计", sub: "操作 · LLM" },
  { id: "sec-showcase", no: "⑦", main: "五态示范", sub: "溯源徽章" },
  { id: "sec-settings", no: "⑧", main: "设置", sub: "LLM · Tushare" },
];

/** opsStageNav(批9 IA,同决策/研究):T1 参数化收编 → 共享 <StageNav>(行为不变)。 */
export function OpsStageNav() {
  return <StageNav stages={OPS_STAGES} />;
}
