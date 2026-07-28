import { describe, it, expect } from "vitest";
import { buildBatchItems, batchResultMessage, stageByCode } from "./watchlist";
import type { WatchlistRow } from "../schemas/watchlist";

describe("buildBatchItems · 入池 payload 组装(FE-1 K-1)", () => {
  it("source/source_ref_id/note 组装齐全(ref 归一化 string、note trim)", () => {
    const body = buildBatchItems([{ ts_code: "600519.SH", stock_name: "贵州茅台" }], "SCREENER", "PE<30 且 ROE>15%", " 白酒龙头 ");
    expect(body.items).toEqual([{ ts_code: "600519.SH", source: "SCREENER", source_ref_id: "PE<30 且 ROE>15%", note: "白酒龙头" }]);
  });

  it("可选字段仅有值才带(无 ref/note 不出现键·契约向后兼容)", () => {
    const body = buildBatchItems([{ ts_code: "300750.SZ" }], "EVENT");
    expect(body.items[0]).toEqual({ ts_code: "300750.SZ", source: "EVENT" });
    expect("source_ref_id" in body.items[0]).toBe(false);
    expect("note" in body.items[0]).toBe(false);
  });

  it("EVENT/THEME 数字引用 id → string 归一", () => {
    expect(buildBatchItems([{ ts_code: "000333.SZ" }], "EVENT", 42).items[0].source_ref_id).toBe("42");
    expect(buildBatchItems([{ ts_code: "000333.SZ" }], "THEME", 3).items[0].source_ref_id).toBe("3");
  });

  it("过滤空 ts_code + 按 ts_code 去重(保首个)", () => {
    const body = buildBatchItems(
      [{ ts_code: "600519.SH" }, { ts_code: "" }, { ts_code: null }, { ts_code: "600519.SH" }, { ts_code: " 601012.SH " }],
      "SCREENER",
    );
    expect(body.items.map((i) => i.ts_code)).toEqual(["600519.SH", "601012.SH"]);
  });
});

describe("stageByCode · ts_code → stage 映射(FE-4 三页接入·唯一源 watchlist)", () => {
  const row = (over: Partial<WatchlistRow>): WatchlistRow => ({ ts_code: "600519.SH", ...over }) as WatchlistRow;

  it("直映 stage;缺省(旧行)归 CANDIDATE(B-1 回填口径);不在池的标的不入 Map(不渲徽标)", () => {
    const m = stageByCode([row({ ts_code: "600519.SH", stage: "VERIFYING" }), row({ ts_code: "000333.SZ", stage: null })]);
    expect(m.get("600519.SH")).toBe("VERIFYING");
    expect(m.get("000333.SZ")).toBe("CANDIDATE");
    expect(m.has("999999.SZ")).toBe(false);
  });

  it("同 code 多行取首行(防御重复);空 ts_code 跳过", () => {
    const m = stageByCode([row({ stage: "VERIFIED" }), row({ stage: "CANDIDATE" }), { stage: "HOLDING" } as WatchlistRow]);
    expect(m.get("600519.SH")).toBe("VERIFIED");
    expect(m.size).toBe(1);
  });
});

describe("batchResultMessage · created/skipped 聚合轻提示", () => {
  it("created + skipped 原因聚合(去重)", () => {
    expect(
      batchResultMessage({ created: 2, skipped: [{ ts_code: "a", reason: "已在池" }, { ts_code: "b", reason: "已在池" }, { ts_code: "c", reason: "已持仓" }] }),
    ).toBe("已入池 2 只 · 跳过 3 只(已在池 / 已持仓)");
  });

  it("全 skip 不算失败(幂等诚实提示);全 created 无跳过段;空结果兜底", () => {
    expect(batchResultMessage({ created: 0, skipped: [{ ts_code: "a", reason: "已在池" }] })).toBe("跳过 1 只(已在池)");
    expect(batchResultMessage({ created: 3, skipped: [] })).toBe("已入池 3 只");
    expect(batchResultMessage({ created: 0, skipped: [] })).toBe("无可入池标的");
  });
});
