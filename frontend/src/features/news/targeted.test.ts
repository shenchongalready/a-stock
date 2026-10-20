import { describe, it, expect } from "vitest";
import { targetedNewsParams, TARGETED_MATCH_METHOD } from "./targeted";

describe("targetedNewsParams · 定向新闻查询参数(FE-7 P1 · K-5)", () => {
  it("match_method 常量 targeted_fetch(契约字面,防漂移)", () => {
    expect(TARGETED_MATCH_METHOD).toBe("targeted_fetch");
    expect(targetedNewsParams().match_method).toBe("targeted_fetch");
  });

  it("ts_code 仅有值才带(个股定向 vs 今日全集两形态);limit 可调", () => {
    expect(targetedNewsParams("600519.SH", 5)).toEqual({ match_method: "targeted_fetch", limit: 5, ts_code: "600519.SH" });
    const noCode = targetedNewsParams(null, 3);
    expect(noCode).toEqual({ match_method: "targeted_fetch", limit: 3 });
    expect("ts_code" in noCode).toBe(false);
  });
});
