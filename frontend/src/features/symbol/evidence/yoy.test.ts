import { describe, it, expect } from "vitest";
import { yoyFromSeries } from "./yoy";

describe("yoyFromSeries", () => {
  it("季报同季对齐:最新 Q1 vs 去年 Q1 算正常同比%", () => {
    const series = [
      { end_date: "20250331", roe: 28.5 },
      { end_date: "20251231", roe: 31.0 }, // 年报,MMDD 不同,不应被当同期
      { end_date: "20260331", roe: 32.1 },
    ];
    // (32.1-28.5)/28.5*100 = 12.63…
    expect(yoyFromSeries(series, "roe")).toBeCloseTo(12.6316, 3);
  });

  it("年报同年对齐:最新 12-31 vs 去年 12-31", () => {
    const series = [
      { end_date: "20241231", eps: 14.0 },
      { end_date: "20251231", eps: 18.2 },
    ];
    // (18.2-14)/14*100 = 30
    expect(yoyFromSeries(series, "eps")).toBeCloseTo(30, 6);
  });

  it("负基数 → null(同比%失真)", () => {
    const series = [
      { end_date: "20250331", eps: -2.0 },
      { end_date: "20260331", eps: 1.0 },
    ];
    expect(yoyFromSeries(series, "eps")).toBeNull();
  });

  it("零基数 → null", () => {
    const series = [
      { end_date: "20250331", roe: 0 },
      { end_date: "20260331", roe: 5 },
    ];
    expect(yoyFromSeries(series, "roe")).toBeNull();
  });

  it("无去年同期 → null(最新 Q1 但缺去年 Q1)", () => {
    const series = [
      { end_date: "20251231", roe: 31.0 },
      { end_date: "20260331", roe: 32.1 },
    ];
    expect(yoyFromSeries(series, "roe")).toBeNull();
  });

  it("负同比:今年低于去年(正基数)→ 负%", () => {
    const series = [
      { end_date: "20250331", grossprofit_margin: 92.0 },
      { end_date: "20260331", grossprofit_margin: 91.5 },
    ];
    expect(yoyFromSeries(series, "grossprofit_margin")).toBeCloseTo(-0.5435, 3);
  });

  it("空/缺字段 → null", () => {
    expect(yoyFromSeries([], "roe")).toBeNull();
    expect(yoyFromSeries(undefined, "roe")).toBeNull();
    expect(yoyFromSeries([{ end_date: "20260331" }], "roe")).toBeNull();
  });

  it("数字字符串亦可解析", () => {
    const series = [
      { end_date: "2025-03-31", roe: "20" },
      { end_date: "2026-03-31", roe: "25" },
    ];
    expect(yoyFromSeries(series, "roe")).toBeCloseTo(25, 6);
  });
});
