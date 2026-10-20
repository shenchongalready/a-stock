import { describe, expect, it } from "vitest";
import { newsSentimentTone } from "./sentiment";

describe("newsSentimentTone", () => {
  it.each([
    ["利多", "bull"], ["利好", "bull"], ["正面", "bull"], ["乐观", "bull"],
    ["看多", "bull"], ["偏多", "bull"], ["positive", "bull"], ["bull", "bull"],
    ["利空", "bear"], ["负面", "bear"], ["悲观", "bear"], ["看空", "bear"],
    ["偏空", "bear"], ["negative", "bear"], ["bear", "bear"],
  ] as const)("%s → %s", (value, tone) => {
    expect(newsSentimentTone(value)).toBe(tone);
  });

  it("大小写/首尾空白稳定，未知与空值保持 neutral", () => {
    expect(newsSentimentTone("  PoSiTiVe  ")).toBe("bull");
    expect(newsSentimentTone("  BEAR  ")).toBe("bear");
    for (const value of ["", "   ", "震荡", null, undefined]) {
      expect(newsSentimentTone(value)).toBe("neutral");
    }
  });
});
