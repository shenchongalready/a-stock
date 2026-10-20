import { describe, expect, it } from "vitest";
import {
  ALERT_EVALUATION_STATUS_LABELS,
  ALERT_RULE_STATUS_LABELS,
  ALERT_RULE_TYPE_LABELS,
  PRIORITY_LABELS,
  TRADE_PLAN_STATUS_LABELS,
  TRADE_SIDE_LABELS,
  WORKBENCH_STATUS_LABELS,
  labelOf,
} from "./enumLabels";

describe("enumLabels", () => {
  it.each([
    [TRADE_SIDE_LABELS, "BUY", "买入"],
    [TRADE_SIDE_LABELS, "SELL", "卖出"],
    [TRADE_PLAN_STATUS_LABELS, "DRAFT", "草稿"],
    [TRADE_PLAN_STATUS_LABELS, "ACTIVE", "生效中"],
    [TRADE_PLAN_STATUS_LABELS, "QUEUED", "部分成交"],
    [TRADE_PLAN_STATUS_LABELS, "FILLED", "已成交"],
    [TRADE_PLAN_STATUS_LABELS, "EXPIRED", "已过期"],
    [TRADE_PLAN_STATUS_LABELS, "ABANDONED", "已放弃"],
    [ALERT_RULE_STATUS_LABELS, "ACTIVE", "监控中"],
    [ALERT_RULE_STATUS_LABELS, "PAUSED", "已暂停"],
    [ALERT_RULE_STATUS_LABELS, "TRIGGERED", "已触发"],
    [ALERT_RULE_STATUS_LABELS, "EXPIRED", "已过期"],
    [ALERT_EVALUATION_STATUS_LABELS, "WIRED", "已接入"],
    [ALERT_EVALUATION_STATUS_LABELS, "MODELED_NOT_WIRED", "已建模未接入"],
    [WORKBENCH_STATUS_LABELS, "CANDIDATE", "候选池"],
    [WORKBENCH_STATUS_LABELS, "REPORT_DONE", "研判已完成"],
    [WORKBENCH_STATUS_LABELS, "EVENT_HIT", "事件命中"],
    [WORKBENCH_STATUS_LABELS, "ALERT", "价格预警"],
    [WORKBENCH_STATUS_LABELS, "REVIEW_DUE", "复盘到期"],
    [PRIORITY_LABELS, "LOW", "低"],
    [PRIORITY_LABELS, "MEDIUM", "中"],
    [PRIORITY_LABELS, "HIGH", "高"],
    [ALERT_RULE_TYPE_LABELS, "PRICE_REACH_BUY", "到达买入价"],
    [ALERT_RULE_TYPE_LABELS, "PRICE_REACH_SELL", "到达卖出价"],
    [ALERT_RULE_TYPE_LABELS, "DROP_BELOW_COST_PCT", "跌破成本比例"],
    [ALERT_RULE_TYPE_LABELS, "STOP_LOSS", "止损"],
    [ALERT_RULE_TYPE_LABELS, "TAKE_PROFIT", "止盈"],
    [ALERT_RULE_TYPE_LABELS, "VALUATION_LOW_PCTL", "估值低分位"],
    [ALERT_RULE_TYPE_LABELS, "MAJOR_NEGATIVE_EVENT", "重大负面事件"],
  ])("%s 中的 %s 显示为 %s", (dict, raw, label) => {
    expect(labelOf(dict, raw)).toBe(label);
  });

  it("未知值保留原始大小写和内容，空白值诚实显示短横线", () => {
    expect(labelOf(TRADE_SIDE_LABELS, "HOLD")).toBe("HOLD");
    expect(labelOf(TRADE_SIDE_LABELS, "buy")).toBe("buy");
    expect(labelOf(TRADE_SIDE_LABELS, " BUY ")).toBe(" BUY ");
    expect(labelOf(TRADE_SIDE_LABELS, "")).toBe("—");
    expect(labelOf(TRADE_SIDE_LABELS, "   ")).toBe("—");
    expect(labelOf(TRADE_SIDE_LABELS, null)).toBe("—");
    expect(labelOf(TRADE_SIDE_LABELS, undefined)).toBe("—");
  });

  it.each(["constructor", "toString", "__proto__"])("原型属性名 %s 必须按未知值原样返回", (raw) => {
    expect(labelOf(TRADE_SIDE_LABELS, raw)).toBe(raw);
  });

  it("公共字典在运行时只读", () => {
    for (const dict of [
      TRADE_SIDE_LABELS,
      TRADE_PLAN_STATUS_LABELS,
      ALERT_RULE_STATUS_LABELS,
      ALERT_EVALUATION_STATUS_LABELS,
      WORKBENCH_STATUS_LABELS,
      PRIORITY_LABELS,
      ALERT_RULE_TYPE_LABELS,
    ]) {
      expect(Object.isFrozen(dict)).toBe(true);
    }
  });
});
