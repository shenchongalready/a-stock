import { StageNav } from "./StageNav";

const SAMPLE = [
  { id: "sec-a", no: "①", main: "决策卡", sub: "立计划" },
  { id: "sec-b", no: "②", main: "决策日志", sub: "执行 · 复盘" },
  { id: "sec-c", no: "③", main: "埋伏 / 预警", sub: "监控" },
  { id: "sec-d", no: "④", main: "行为偏差", sub: "纠偏" },
  { id: "sec-e", no: "⑤", main: "影子账户", sub: "对照" },
];

/** 参数化阶段导航(Decision/Lab/Ops 三页共用;点击锚点滚动)。 */
export const StageNavRow = () => (
  <div className="bg-page p-sp-4">
    <StageNav stages={SAMPLE} />
  </div>
);
