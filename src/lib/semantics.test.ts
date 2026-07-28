import { describe, it, expect } from "vitest";
import { toTradeSide, toRatio, isBuy, isAlertTriggered, isWired } from "./semantics";

describe("toRatio · 量纲归一(4 处收编)", () => {
  it(">1 视为百分数 → /100", () => {
    expect(toRatio(34.2)).toBeCloseTo(0.342);
  });
  it("≤1 视为 ratio 原样", () => {
    expect(toRatio(0.58)).toBe(0.58);
    expect(toRatio(1)).toBe(1);
  });
  it("空 → null", () => {
    expect(toRatio(null)).toBeNull();
    expect(toRatio(undefined)).toBeNull();
  });
});

describe("isBuy · 买/加仓方向(4 处 + 2 内联收编,词表并集)", () => {
  it.each(["买入", "BUY", "long", "增持", "加仓"])("%s → true", (v) => {
    expect(isBuy(v)).toBe(true);
  });
  it.each(["卖出", "SELL", "short", null, undefined, ""])("%s → false", (v) => {
    expect(isBuy(v as string | null | undefined)).toBe(false);
  });
});

describe("isAlertTriggered · 精确枚举(FE-F3 P1-05:status∈{ACTIVE,PAUSED,TRIGGERED,EXPIRED})", () => {
  it("唯 TRIGGERED → true", () => {
    expect(isAlertTriggered("TRIGGERED")).toBe(true);
  });
  it.each(["ACTIVE", "PAUSED", "EXPIRED", "待触发", "hit", "MAJOR", "已触发", "", null, undefined])("%s → false(原 substring 词表两误判一并废)", (v) => {
    expect(isAlertTriggered(v as string | null | undefined)).toBe(false);
  });
});

describe("isWired · 精确枚举(FE-F3 P1-05:evaluation_status∈{WIRED,MODELED_NOT_WIRED}=能力接入态)", () => {
  it("唯 WIRED → true", () => {
    expect(isWired("WIRED")).toBe(true);
  });
  it("★MODELED_NOT_WIRED → false(原反向 substring !/pending|none|未|待/ 把未接线误判成已接入)", () => {
    expect(isWired("MODELED_NOT_WIRED")).toBe(false);
  });
  it.each(["", null, undefined])("%s → false", (v) => {
    expect(isWired(v as string | null | undefined)).toBe(false);
  });
});

describe("toTradeSide · URLBUG-R2(方向→canonical side,后端 422 教训)", () => {
  it("买词并集 → BUY", () => {
    expect(toTradeSide("买入")).toBe("BUY");
    expect(toTradeSide("买")).toBe("BUY");
    expect(toTradeSide("加仓")).toBe("BUY");
    expect(toTradeSide("buy")).toBe("BUY");
    expect(toTradeSide("LONG")).toBe("BUY");
  });
  it("卖出/卖/减仓 → SELL", () => {
    expect(toTradeSide("卖出")).toBe("SELL");
    expect(toTradeSide("卖")).toBe("SELL");
    expect(toTradeSide("减仓")).toBe("SELL");
  });
  it("空/未知非买词 → SELL(调用方 Select 二元值域,钉现行为)", () => {
    expect(toTradeSide(null)).toBe("SELL");
    expect(toTradeSide("")).toBe("SELL");
  });
});
