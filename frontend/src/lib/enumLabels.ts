export type EnumLabelDictionary = Readonly<Record<string, string>>;

export const TRADE_SIDE_LABELS = Object.freeze({
  BUY: "买入",
  SELL: "卖出",
});

export const TRADE_PLAN_STATUS_LABELS = Object.freeze({
  DRAFT: "草稿",
  ACTIVE: "生效中",
  QUEUED: "部分成交",
  FILLED: "已成交",
  EXPIRED: "已过期",
  ABANDONED: "已放弃",
});

export const ALERT_RULE_STATUS_LABELS = Object.freeze({
  ACTIVE: "监控中",
  PAUSED: "已暂停",
  TRIGGERED: "已触发",
  EXPIRED: "已过期",
});

export const ALERT_EVALUATION_STATUS_LABELS = Object.freeze({
  WIRED: "已接入",
  MODELED_NOT_WIRED: "已建模未接入",
});

export const WORKBENCH_STATUS_LABELS = Object.freeze({
  CANDIDATE: "候选池",
  REPORT_DONE: "研判已完成",
  EVENT_HIT: "事件命中",
  ALERT: "价格预警",
  REVIEW_DUE: "复盘到期",
});

export const PRIORITY_LABELS = Object.freeze({
  LOW: "低",
  MEDIUM: "中",
  HIGH: "高",
});

export const ALERT_RULE_TYPE_LABELS = Object.freeze({
  PRICE_REACH_BUY: "到达买入价",
  PRICE_REACH_SELL: "到达卖出价",
  DROP_BELOW_COST_PCT: "跌破成本比例",
  STOP_LOSS: "止损",
  TAKE_PROFIT: "止盈",
  VALUATION_LOW_PCTL: "估值低分位",
  MAJOR_NEGATIVE_EVENT: "重大负面事件",
});

export function labelOf(dict: EnumLabelDictionary, raw: string | null | undefined): string {
  if (raw == null || raw.trim() === "") return "—";
  return Object.hasOwn(dict, raw) ? dict[raw] : raw;
}
