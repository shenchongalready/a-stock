import { describe, it, expect } from "vitest";
import { stockRelevanceTier } from "./relevance";
import type { MatchedStock } from "@/api/schemas/news";

const m = (over: Partial<MatchedStock>): MatchedStock => ({ ts_code: "600519.SH", ...over }) as MatchedStock;

describe("stockRelevanceTier · 行级关联强度档(FE-HANDOFF-037 · K-5)", () => {
  it("套档边界:=0.9 确定 / =0.85 提及 / 0.849 无档(诚实不显)", () => {
    expect(stockRelevanceTier([m({ confidence: 0.9 })], "600519.SH")?.tier).toBe("确定关联");
    expect(stockRelevanceTier([m({ confidence: 0.85 })], "600519.SH")?.tier).toBe("提及关联");
    expect(stockRelevanceTier([m({ confidence: 0.849 })], "600519.SH")).toBeNull();
  });

  it("同 ts_code 多 relation_type 链 → 取 max confidence", () => {
    const r = stockRelevanceTier(
      [m({ relation_type: "mentioned", confidence: 0.86 }), m({ relation_type: "subject", confidence: 0.93 })],
      "600519.SH",
    );
    expect(r?.tier).toBe("确定关联");
    expect(r?.confidence).toBe(0.93);
  });

  it("个股上下文按当前 ts_code 过滤(show-all 路径别取别家链)", () => {
    const matched = [m({ ts_code: "000001.SZ", confidence: 0.95 }), m({ ts_code: "600519.SH", confidence: 0.86 })];
    const r = stockRelevanceTier(matched, "600519.SH");
    expect(r?.tier).toBe("提及关联"); // 不被别家 0.95 拉高
    expect(r?.ts_code).toBe("600519.SH");
  });

  it("Set scope(今日持仓块·复审口径)→ 持仓 ∩ matched 交集 max + 锚标的;**持仓外强链不入档**(DE-FAB 禁全量)", () => {
    const holdings = new Set(["300750.SZ"]);
    const r = stockRelevanceTier(
      [
        m({ ts_code: "000858.SZ", name: "五粮液", confidence: 0.95 }), // 非持仓强链 → 滤除,不误导
        m({ ts_code: "300750.SZ", name: "宁德时代", confidence: 0.86 }),
      ],
      holdings,
    );
    expect(r?.tier).toBe("提及关联"); // 不被非持仓 0.95 拉高
    expect(r?.name).toBe("宁德时代"); // 锚标的
    // 持仓集合内全无 ≥0.85 → null
    expect(stockRelevanceTier([m({ ts_code: "000858.SZ", confidence: 0.95 })], holdings)).toBeNull();
  });

  it("confidence null 条目跳过;无 scope(全量,现无调用方)仍取 max 带名", () => {
    const r = stockRelevanceTier([
      m({ ts_code: "300750.SZ", name: "宁德时代", confidence: 0.92 }),
      m({ ts_code: "600519.SH", name: "贵州茅台", confidence: null }),
    ]);
    expect(r?.tier).toBe("确定关联");
    expect(r?.name).toBe("宁德时代");
  });

  it("空数组(无链常态)→ null;tone:确定=brand / 提及=info(semantic,非 raw hex)", () => {
    expect(stockRelevanceTier([], "600519.SH")).toBeNull();
    expect(stockRelevanceTier([m({ confidence: 0.91 })], "600519.SH")?.tone).toBe("brand");
    expect(stockRelevanceTier([m({ confidence: 0.86 })], "600519.SH")?.tone).toBe("info");
  });
});
