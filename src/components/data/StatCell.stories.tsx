import { StatCell } from "./StatCell";
import { Num } from "@/components/ui/Num";

/**
 * Ladle 铺底:KPI 读数亮/暗双基线(onDark 用于深色 stat 条——浅色主题里即存在的 bg-dark 场景)。
 * 主角大数 <Num kind="large">,sub 挂涨跌 tone="auto"(红涨绿跌)。
 */

export const Light = () => (
  <div className="grid w-96 grid-cols-2 gap-sp-4 rounded-card border border-line bg-card p-sp-4">
    <StatCell label="总资产" value={<Num value={1284500} kind="large" />} sub={<Num value={0.0142} pctMode="ratio" kind="pct" tone="auto" />} />
    <StatCell label="今日盈亏" value={<Num value={4820} kind="large" tone="auto" sig />} sub="覆盖 7/8 持仓" />
  </div>
);

export const OnDark = () => (
  <div className="grid w-96 grid-cols-2 gap-sp-4 rounded-card bg-dark p-sp-4 text-on-dark">
    <StatCell onDark label="总资产" value={<Num value={1284500} kind="large" />} sub={<Num value={-0.0087} pctMode="ratio" kind="pct" tone="auto" sig />} />
    <StatCell onDark label="浮动盈亏" value={<Num value={-1340} kind="large" tone="auto" sig />} sub="含费税口径" />
  </div>
);
