import { describe, it, expect } from "vitest";
import { dayTime } from "./chartTime";

describe("dayTime · trade_date → business day(T1-03 六处收编等价固化)", () => {
  it("YYYYMMDD → YYYY-MM-DD", () => {
    expect(dayTime("20260710")).toBe("2026-07-10");
  });
  it("YYYY-MM-DD 原样透传(replace 后 8 位再重组,输出同形)", () => {
    expect(dayTime("2026-07-10")).toBe("2026-07-10");
  });
  it("非 8 位残缺输入原样透传(不猜)", () => {
    expect(dayTime("2026/7")).toBe("2026/7");
  });
});
