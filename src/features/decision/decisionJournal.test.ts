import { describe, it, expect } from "vitest";
import { isWin, isCompliant } from "./DecisionJournal";

describe("isWin(决策日志胜负判定)", () => {
  it("已实现盈亏 > 0 → 胜", () => expect(isWin({ realized_pnl: 4820 })).toBe(true));
  it("已实现盈亏 < 0 → 负(即便文案含『达标』也以 pnl 为准)", () =>
    expect(isWin({ realized_pnl: -320, result: "未达标" })).toBe(false));
  it("已实现盈亏 = 0 → 非胜", () => expect(isWin({ realized_pnl: 0 })).toBe(false));
  it("无 pnl + 文案『达标』→ 胜", () => expect(isWin({ result: "达标" })).toBe(true));
  it("无 pnl + 文案『未达标』→ 负(负向前缀排除,回归 bug)", () => expect(isWin({ result: "未达标" })).toBe(false));
  it("无 pnl + 文案『止损』→ 非胜", () => expect(isWin({ result: "止损" })).toBe(false));
});

describe("isCompliant(依从判定)", () => {
  it("『依从』→ true", () => expect(isCompliant({ compliance: "依从" })).toBe(true));
  it("『未依从』→ false(负向前缀排除,回归 bug:不被 /依从/ 命中)", () =>
    expect(isCompliant({ compliance: "未依从" })).toBe(false));
  it("『不遵守』→ false", () => expect(isCompliant({ compliance: "不遵守" })).toBe(false));
  it("空 → false", () => expect(isCompliant({})).toBe(false));
});
