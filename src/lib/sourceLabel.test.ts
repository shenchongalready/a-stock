import { describe, it, expect } from "vitest";
import { sourceDisplay } from "./sourceLabel";

describe("sourceDisplay · A2 来源词表(已知映射/未知灰码/空)", () => {
  it("已知枚举 → 中文 label", () => {
    expect(sourceDisplay("targeted_fetch")).toEqual({ text: "定向抓取", code: false });
    expect(sourceDisplay("TARGETED_FETCH")).toEqual({ text: "定向抓取", code: false });
  });
  it("未知代码形(下划线/全大写)→ 灰码 fallback,不裸渲", () => {
    expect(sourceDisplay("symbol_header")).toEqual({ text: "symbol_header", code: true });
    expect(sourceDisplay("TEST")).toEqual({ text: "TEST", code: true });
    expect(sourceDisplay("P9-SMOKE")).toEqual({ text: "P9-SMOKE", code: true });
  });
  it("中文/常规媒体名直渲", () => {
    expect(sourceDisplay("上海证券报")).toEqual({ text: "上海证券报", code: false });
    expect(sourceDisplay("Reuters")).toEqual({ text: "Reuters", code: false });
  });
  it("空/空白 → null(调用方不渲)", () => {
    expect(sourceDisplay(null)).toBeNull();
    expect(sourceDisplay("  ")).toBeNull();
  });
});
