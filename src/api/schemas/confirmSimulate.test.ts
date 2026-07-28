import { describe, it, expect } from "vitest";
import { confirmSimulateSchema } from "./decision";

describe("confirmSimulateSchema · K-6 弱约束(承重 verdict+checks·C/D 逐字段兜底)", () => {
  it("完整四组响应正常解析", () => {
    const r = confirmSimulateSchema.parse({
      simulated: true,
      verdict: "ok",
      checks: [{ key: "price_sanity", label: "价格合理性", status: "pass", message: "ok" }],
      context: { ts_code: "600519.SH", name: "贵州茅台", last_price: 1724.5, pct_chg: 2.65 },
      preview: { est_qty: 100, est_cost: 172450, est_fees: 96.5, position_impact: { before_weight: 0.12, after_weight: 0.26, cash_used: 172546.5 }, risk_reward: { potential_gain: 15550, potential_loss: 7450, rr_ratio: 2.09 } },
    });
    expect(r.verdict).toBe("ok");
    expect(r.checks[0].status).toBe("pass");
    expect(r.preview?.risk_reward?.rr_ratio).toBe(2.09);
  });

  it("verdict/check.status 非法值 → catch 兜底 warn(不炸整包)", () => {
    const r = confirmSimulateSchema.parse({
      simulated: true,
      verdict: "unknown_future_value",
      checks: [{ key: "x", status: "weird" }],
    });
    expect(r.verdict).toBe("warn");
    expect(r.checks[0].status).toBe("warn");
  });

  it("弱约束:preview 局部 null 直穿(est_fees/risk_reward 缺 → 渲「—」域)、context 缺省 → nullish", () => {
    const r = confirmSimulateSchema.parse({
      simulated: true,
      verdict: "warn",
      checks: [],
      preview: { est_qty: 500, est_cost: 95600, est_fees: null, position_impact: { before_weight: 0.05, after_weight: 0.11, cash_used: null }, risk_reward: null },
    });
    expect(r.preview?.est_fees).toBeNull();
    expect(r.preview?.risk_reward).toBeNull();
    expect(r.preview?.position_impact?.cash_used).toBeNull();
    expect(r.context).toBeUndefined();
  });

  it("simulated 非布尔 → 整体拒(红线回显承重,不兜底伪造)", () => {
    expect(confirmSimulateSchema.safeParse({ verdict: "ok", checks: [] }).success).toBe(false);
  });
});
