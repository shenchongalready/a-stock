/**
 * FE-6 IA 边界单一真相(纯函数,⌘K / 今日页共用):
 * 「个股」= **向前看的验证工位**(看票/研判完成落这);「研究中心」= **向后看的档案库与研究设施**(历史研报/复盘/结论落这)。
 * 决策动作仍收口决策中心(D-9:今日只留摘要+直达,不出现完整决策卡)。
 */

/** A 股裸 6 位代码 → 交易所后缀推断(60/68/9→SH[920 除外],00/2/30→SZ,4/8/920→BJ);已带后缀则归一化大写。非代码输入返 null。 */
export function inferTsCode(input: string): string | null {
  const raw = input.trim().toUpperCase();
  const suffixed = /^(\d{6})\.(SH|SZ|BJ)$/.exec(raw);
  if (suffixed) return `${suffixed[1]}.${suffixed[2]}`;
  if (!/^\d{6}$/.test(raw)) return null;
  if (/^92\d{4}$/.test(raw)) return `${raw}.BJ`; // 920xxx 北交所(先于 9→SH;900xxx 沪B 不受影响)
  const head = raw[0];
  if (head === "6" || head === "9") return `${raw}.SH`;
  if (head === "0" || head === "2" || head === "3") return `${raw}.SZ`;
  if (head === "4" || head === "8") return `${raw}.BJ`;
  return null;
}

/** 研判完成通知落点:有标的 → 个股验证工位;无标的(如盘前简报)→ 研报库档案。 */
export function reportDest(subjectTsCode?: string | null): string {
  return subjectTsCode ? `/s/${subjectTsCode}` : "/lab#sec-library";
}

/** 待办条目里指向「研判/研报完成」的 kind 关键词(前向兼容 K-3 的 REPORT_DONE,现网 alert 类不命中)。 */
const REPORT_KIND = /report|research|研判|研报/i;

/** 今日待办行落点:研判完成类且有标的 → 个股;其余动作(止盈/止损/预警…)收口决策中心(D-9)。 */
export function todoDest(item: {
  kind?: string | null;
  action_type?: string | null;
  source_type?: string | null;
  ts_code?: string | null;
}): string {
  const tag = `${item.kind ?? ""} ${item.action_type ?? ""} ${item.source_type ?? ""}`;
  if (item.ts_code && REPORT_KIND.test(tag)) return `/s/${item.ts_code}`;
  return "/decision";
}

/** ⌘K「研究中心 · 档案库」静态入口(锚点直达 LabPage 区块;keywords 供 cmdk 模糊命中)。 */
export const ARCHIVE_ENTRIES = [
  { id: "lab-library", label: "研报库 · 历史研判", desc: "档案", path: "/lab#sec-library", keywords: "历史报告 研报 档案 archive report" },
  { id: "lab-recs", label: "建议追踪 · 复盘胜率", desc: "档案", path: "/lab#sec-recs", keywords: "复盘 胜率 档案 review" },
  { id: "lab-conclusions", label: "研究结论 · 因子/事件", desc: "档案", path: "/lab#sec-conclusions", keywords: "结论 因子 事件 档案" },
  { id: "lab-backtest", label: "回测验证 · 三重验证", desc: "研究设施", path: "/lab#sec-backtest", keywords: "回测 验证 backtest" },
] as const;
