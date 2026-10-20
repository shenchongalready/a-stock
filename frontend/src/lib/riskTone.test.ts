import { describe, it, expect } from "vitest";
import { riskBadgeTone } from "./riskTone";

describe("riskBadgeTone · 风险判断状态语义(§2.3 红线:零涨跌色)", () => {
  it("高风险/严重/差评级 → warn(琥珀警示,非红)", () => {
    for (const v of ["高", "偏高", "重大", "严重", "差", "high", "HIGH", "D", "E-", "F"]) expect(riskBadgeTone(v)).toBe("warn");
  });
  it("低风险/轻微/优评级 → info(中性蓝,非绿)", () => {
    for (const v of ["低", "轻微", "稳健", "优", "low", "A", "B+"]) expect(riskBadgeTone(v)).toBe("info");
  });
  it("中档/未知/空 → neutral", () => {
    for (const v of ["中", "medium", "C", "??", "", null, undefined]) expect(riskBadgeTone(v)).toBe("neutral");
  });
  it("回归钉:'medium' 不被字母档正则误命中(原 [D-F] 裸正则会吃 d/e)", () => {
    expect(riskBadgeTone("medium")).toBe("neutral");
    expect(riskBadgeTone("Medium")).toBe("neutral");
  });
  it("红线:任意输入永不返回涨跌色", () => {
    const FORBIDDEN = ["bull", "bear", "auto"];
    for (const v of ["高", "低", "中", "重大", "轻微", "A", "F", "high", "low", "medium", "garbage", "", null, undefined]) {
      expect(FORBIDDEN).not.toContain(riskBadgeTone(v));
    }
  });
});
