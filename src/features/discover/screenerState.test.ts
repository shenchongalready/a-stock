import { describe, it, expect } from "vitest";
import { screenerState } from "./screenerState";

const resp = (over: Record<string, unknown>) =>
  ({ query: "", items: [], columns: [], conditions: [], status: null, error: null, x_claw_configured: null, ...over }) as unknown as Parameters<typeof screenerState>[0];

describe("screenerState · 选股响应三态(FE-FIX-005)", () => {
  it("未配置(x_claw_configured=false)→ not_configured(仅真未配)", () => {
    expect(screenerState(resp({ x_claw_configured: false, status: "FAIL", error: "问财(x_claw)未配置" })).kind).toBe("not_configured");
  });

  it("已配 FAIL(no data)→ no_result + 诚实 message(不再说「未配置」)", () => {
    const s = screenerState(resp({ x_claw_configured: true, status: "FAIL", error: "no data." }));
    expect(s.kind).toBe("no_result");
    expect(s.message).toBe("no data.");
  });

  it("已配 OK 但 items 空 → no_result(message 兜底文案)", () => {
    const s = screenerState(resp({ x_claw_configured: true, status: "SUCCESS", items: [] }));
    expect(s.kind).toBe("no_result");
    expect(s.message).toBe("未匹配到标的");
  });

  it("已配 OK 有料 → ok", () => {
    expect(screenerState(resp({ x_claw_configured: true, status: "SUCCESS", items: [{ ts_code: "600519.SH" }] })).kind).toBe("ok");
  });

  it("MSW-MIRROR ⑨:NEED_CONFIG + 已配置(token 失效)→ not_configured(显真 error,不误报「无匹配」)", () => {
    expect(screenerState({ status: "NEED_CONFIG", error: "Access_Token is expired or ilegal.", x_claw_configured: true, items: [], columns: [] } as never)).toEqual({ kind: "not_configured" });
  });
});
