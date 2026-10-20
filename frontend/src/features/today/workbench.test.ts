import { describe, it, expect } from "vitest";
import { mapGroupsToSlots, groupedItemDest, WORKBENCH_GROUPS } from "./workbench";
import type { ActionItem, ActionQueueGroup } from "@/api/schemas/decision";

const item = (over: Partial<ActionItem>): ActionItem => ({ ts_code: "600519.SH", action: "ALERT_TRIGGER", actionable: true, ...over }) as ActionItem;
const group = (key: string, count: number, top: ActionItem[] = []): ActionQueueGroup => ({ key, count, top });

describe("mapGroupsToSlots · K-3 服务端 5 键 → 4 展示槽(S2)", () => {
  it("VERIFY/REPORT/REVIEW 直映;EVENT+ALERT 合并(count 相加)", () => {
    const slots = mapGroupsToSlots([
      group("VERIFY", 5, [item({ id: null, action: "GO_VERIFY", actionable: false })]),
      group("REPORT", 2, [item({ action: "READ_REPORT", source_type: "research_report" })]),
      group("EVENT", 3, [item({ id: 11, priority: 20 })]),
      group("REVIEW", 0),
      group("ALERT", 4, [item({ id: 12, priority: 10 })]),
    ]);
    expect(slots.VERIFY.count).toBe(5);
    expect(slots.REPORT.count).toBe(2);
    expect(slots.REVIEW.count).toBe(0);
    expect(slots.ALERT.count).toBe(7); // 3 + 4
  });

  it("EVENT+ALERT top 合并按 priority ASC(小值=高优先·对齐服务端)取前 3;null 沉底", () => {
    const slots = mapGroupsToSlots([
      group("EVENT", 2, [item({ id: 1, priority: 30 }), item({ id: 2, priority: null })]),
      group("ALERT", 2, [item({ id: 3, priority: 10 }), item({ id: 4, priority: 20 })]),
    ]);
    expect(slots.ALERT.top.map((i) => i.id)).toEqual([3, 4, 1]); // 10 < 20 < 30;null 被截掉
  });

  it("缺键容错(服务端漏组 → count 0 · top [],渲染层不判 undefined)", () => {
    const slots = mapGroupsToSlots([]);
    for (const def of WORKBENCH_GROUPS) {
      expect(slots[def.key]).toEqual({ count: 0, top: [] });
    }
  });

  it("键大小写容错", () => {
    expect(mapGroupsToSlots([group("verify", 3)]).VERIFY.count).toBe(3);
  });

  it("组头直达落点(FE-6 边界+复审裁定):VERIFY→发现、ALERT→决策、REVIEW→决策(对齐 B-5 决策日志)、REPORT 动态", () => {
    const dest = Object.fromEntries(WORKBENCH_GROUPS.map((g) => [g.key, g.dest]));
    expect(dest).toEqual({ VERIFY: "/discover", REPORT: null, ALERT: "/decision", REVIEW: "/decision" });
  });

  it("工作台 subtitle 全部显示中文，不改变内部分组 key", () => {
    expect(WORKBENCH_GROUPS.map(({ key, sub }) => [key, sub])).toEqual([
      ["VERIFY", "候选池"],
      ["REPORT", "研判已完成"],
      ["ALERT", "事件命中与价格预警"],
      ["REVIEW", "复盘到期"],
    ]);
  });
});

describe("groupedItemDest · actionable 分流(伪 item→个股,真 item 守 FE-6)", () => {
  it("VERIFY 伪 item(actionable=false/GO_VERIFY)→ 个股;payload.ts_code 优先", () => {
    expect(groupedItemDest(item({ id: null, action: "GO_VERIFY", actionable: false, ts_code: "600519.SH", payload: { ts_code: "000001.SZ" } }))).toBe("/s/000001.SZ");
    expect(groupedItemDest(item({ id: null, action: "GO_VERIFY", actionable: false }))).toBe("/s/600519.SH");
  });

  it("真 item:研判类 → 个股(FE-6 todoDest 同源);预警/动作类 → 决策中心", () => {
    expect(groupedItemDest(item({ action: "READ_REPORT", source_type: "research_report" }))).toBe("/s/600519.SH");
    expect(groupedItemDest(item({ action: "ALERT_TRIGGER", source_type: "alert" }))).toBe("/decision");
    expect(groupedItemDest(item({ action: "REVIEW_DUE", source_type: "review" }))).toBe("/decision");
  });
});
