import { describe, it, expect } from "vitest";
import { degradeReason } from "./degradeReason";

describe("degradeReason · 上游降级词表(签名复评④:裸英文错误串 → 中文结构化)", () => {
  it("常见错误串归类中文", () => {
    expect(degradeReason("Request timed out after 10s")).toBe("上游响应超时");
    expect(degradeReason("HTTP 429 rate limit exceeded")).toBe("上游限流,稍后自动恢复");
    expect(degradeReason("service unavailable (503)")).toBe("数据源暂不可用");
    expect(degradeReason("404 not found")).toBe("数据源无本标的数据");
    expect(degradeReason("403 Forbidden: invalid token")).toBe("数据源鉴权失败");
    expect(degradeReason("JSON parse error at line 1")).toBe("上游数据解析失败");
    expect(degradeReason("ECONNREFUSED: connection refused")).toBe("网络连接失败");
  });
  it("不认识/空 → 兜底中文,永不透传英文原串", () => {
    for (const raw of ["weird upstream blob", "", null, undefined]) {
      const out = degradeReason(raw);
      expect(out).toBe("数据源暂时不可用");
      expect(/[a-z]/i.test(out)).toBe(false);
    }
  });
});
