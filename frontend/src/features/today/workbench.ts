import type { ActionItem, ActionQueueGroup } from "@/api/schemas/decision";
import { todoDest } from "@/app/iaBoundary";
import { labelOf, WORKBENCH_STATUS_LABELS } from "@/lib/enumLabels";

/**
 * FE-3 今日工作台(S2 已切 **K-3 服务端分组**:`GET /action-queue?group_by=lifecycle` 5 键 →
 * 前端 4 展示槽,EVENT+ALERT 合并进「持仓·候选预警」)。段1 的 client 端归组(存量 flat 尽力映射)已撤。
 * D-9:今日只留摘要+计数+直达。
 */

export type WorkbenchKey = "VERIFY" | "REPORT" | "ALERT" | "REVIEW";

export interface WorkbenchGroupDef {
  key: WorkbenchKey;
  title: string;
  sub: string;
  /** 组头直达(REPORT 组为 null:落点=最高优先项,无项不显)。 */
  dest: string | null;
}

/** 四组槽定义(顺序即渲染序;直达落点守 FE-6 边界:候选池→发现、动作→决策中心、复盘→组合)。 */
export const WORKBENCH_GROUPS: WorkbenchGroupDef[] = [
  { key: "VERIFY", title: "待验证", sub: labelOf(WORKBENCH_STATUS_LABELS, "CANDIDATE"), dest: "/discover" },
  { key: "REPORT", title: "待读研判", sub: labelOf(WORKBENCH_STATUS_LABELS, "REPORT_DONE"), dest: null },
  { key: "ALERT", title: "持仓·候选预警", sub: `${labelOf(WORKBENCH_STATUS_LABELS, "EVENT_HIT")}与${labelOf(WORKBENCH_STATUS_LABELS, "ALERT")}`, dest: "/decision" },
  { key: "REVIEW", title: "复盘到期", sub: labelOf(WORKBENCH_STATUS_LABELS, "REVIEW_DUE"), dest: "/decision" }, // 复审改:对齐行级 todoDest + B-5 决策日志(复盘写回决策锚)
];

export interface WorkbenchSlot {
  count: number;
  top: ActionItem[];
}

/** priority ASC(小值=高优先,对齐服务端 `ORDER BY priority ASC`;null 沉底)。 */
const byPriorityAsc = (a: ActionItem, b: ActionItem) => (a.priority ?? Infinity) - (b.priority ?? Infinity);

/**
 * K-3 服务端 5 键 → 4 展示槽(纯函数,可测):
 * VERIFY/REPORT/REVIEW 直映;**EVENT+ALERT 合并**(count 相加、top 合并按 priority ASC 取前 3——
 * 与服务端组内序同语义;派工原文 desc 系笔误,后端 priority 小值=高优先,已登偏差)。缺键容错 count=0。
 */
export function mapGroupsToSlots(groups: ActionQueueGroup[]): Record<WorkbenchKey, WorkbenchSlot> {
  const byKey = new Map(groups.map((g) => [g.key.toUpperCase(), g]));
  const pick = (k: string): WorkbenchSlot => {
    const g = byKey.get(k);
    return { count: g?.count ?? 0, top: g?.top ?? [] };
  };
  const event = pick("EVENT");
  const alert = pick("ALERT");
  return {
    VERIFY: pick("VERIFY"),
    REPORT: pick("REPORT"),
    ALERT: {
      count: event.count + alert.count,
      top: [...event.top, ...alert.top].sort(byPriorityAsc).slice(0, 3),
    },
    REVIEW: pick("REVIEW"),
  };
}

/**
 * 行落点(actionable 分流,纯函数):伪 item(actionable=false / GO_VERIFY)→ 个股验证工位
 * (payload.ts_code 优先);真 item → 沿 FE-6 `todoDest`(研判类→个股,其余守决策中心)。
 */
export function groupedItemDest(item: ActionItem): string {
  const payloadCode = typeof item.payload?.ts_code === "string" ? item.payload.ts_code : null;
  const code = payloadCode ?? item.ts_code;
  if (item.actionable === false || item.action === "GO_VERIFY") return code ? `/s/${code}` : "/discover";
  return todoDest({ kind: item.action, source_type: item.source_type, ts_code: code });
}
