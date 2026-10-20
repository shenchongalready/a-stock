import { describe, expect, it } from "vitest";
import { parseAdoptTradePlanForm, parseAdjustTradePlanForm, parseConfirmTradePlanForm } from "./tradePlanFormModel";

describe("tradePlanFormModel · Adopt", () => {
  it("空值→null；价格 0 与仓位 0/100 边界按后端契约保留", () => {
    expect(parseAdoptTradePlanForm({ price: "", positionPercent: "", stop: "", target: "" })).toMatchObject({
      success: true,
      data: { plan_price: null, position_pct: null, stop_loss_price: null, take_profit_price: null },
    });
    expect(parseAdoptTradePlanForm({ price: "0", positionPercent: "100", stop: "0", target: "0" })).toMatchObject({
      success: true,
      data: { plan_price: 0, position_pct: 1, stop_loss_price: 0, take_profit_price: 0 },
    });
    expect(parseAdoptTradePlanForm({ price: "", positionPercent: "0", stop: "", target: "" })).toMatchObject({
      success: true, data: { position_pct: 0 },
    });
  });

  it.each([
    [{ price: "-1", positionPercent: "10", stop: "1", target: "1" }, "price"],
    [{ price: "1", positionPercent: "100.01", stop: "1", target: "1" }, "positionPercent"],
    [{ price: "1", positionPercent: "-0.01", stop: "1", target: "1" }, "positionPercent"],
    [{ price: "1", positionPercent: "10", stop: "NaN", target: "1" }, "stop"],
    [{ price: "1", positionPercent: "10", stop: "1", target: "1e309" }, "target"],
  ] as const)("拒绝负数、越界比例与非有限值", (input, field) => {
    const result = parseAdoptTradePlanForm(input);
    expect(result.success).toBe(false);
    if (!result.success) expect(result.errors[field]).toBeTruthy();
  });
});

describe("tradePlanFormModel · Adjust", () => {
  it("空值从 patch 省略；合法 0 原样保留", () => {
    const empty = parseAdjustTradePlanForm({ price: "", stop: "", target: "" });
    expect(empty).toEqual({ success: true, data: {}, errors: {} });
    expect(parseAdjustTradePlanForm({ price: "0", stop: "0", target: "0" })).toMatchObject({
      success: true,
      data: { plan_price: 0, stop_loss_price: 0, take_profit_price: 0 },
    });
  });

  it.each([
    [{ price: "-1", stop: "", target: "" }, "price"],
    [{ price: "", stop: "NaN", target: "" }, "stop"],
    [{ price: "", stop: "", target: "Infinity" }, "target"],
    [{ price: "1e309", stop: "", target: "" }, "price"],
  ] as const)("拒绝各字段负数与非有限值", (input, field) => {
    const result = parseAdjustTradePlanForm(input);
    expect(result.success).toBe(false);
    if (!result.success) expect(result.errors[field]).toBeTruthy();
  });
});

describe("tradePlanFormModel · Confirm", () => {
  it("空值→null，合法正数保留 confirm 字段名", () => {
    expect(parseConfirmTradePlanForm({ price: "", stop: "", target: "" })).toMatchObject({
      success: true, data: { price: null, stop_loss: null, take_profit: null },
    });
    expect(parseConfirmTradePlanForm({ price: "10", stop: "9", target: "11" })).toMatchObject({
      success: true, data: { price: 10, stop_loss: 9, take_profit: 11 },
    });
  });

  it.each([
    [{ price: "0", stop: "", target: "" }, "price"],
    [{ price: "-1", stop: "", target: "" }, "price"],
    [{ price: "", stop: "NaN", target: "" }, "stop"],
    [{ price: "", stop: "", target: "Infinity" }, "target"],
    [{ price: "1e309", stop: "", target: "" }, "price"],
  ] as const)("拒绝各字段非正/非有限值", (input, field) => {
    const result = parseConfirmTradePlanForm(input);
    expect(result.success).toBe(false);
    if (!result.success) expect(result.errors[field]).toBeTruthy();
  });
});
