import { describe, it, expect } from "vitest";
import { groupPoolRows, poolRowTime, poolSourceMeta } from "./pool";
import { buildWatchlistPatch } from "@/api/hooks/watchlist";
import type { WatchlistRow } from "@/api/schemas/watchlist";

const row = (over: Partial<WatchlistRow>): WatchlistRow => ({ ts_code: "600519.SH", ...over }) as WatchlistRow;

describe("groupPoolRows · 候选池三组分组(FE-2)", () => {
  it("三组直映;stage 缺省(旧行)归 CANDIDATE(B-1 回填口径);DECIDED/HOLDING/ARCHIVED 过滤", () => {
    const g = groupPoolRows([
      row({ id: 1, stage: "CANDIDATE" }),
      row({ id: 2, stage: "VERIFYING" }),
      row({ id: 3, stage: "VERIFIED" }),
      row({ id: 4, stage: null }),
      row({ id: 5, stage: "ARCHIVED" }),
      row({ id: 6, stage: "HOLDING" }),
    ]);
    expect(g.CANDIDATE.map((r) => r.id)).toEqual([1, 4]);
    expect(g.VERIFYING.map((r) => r.id)).toEqual([2]);
    expect(g.VERIFIED.map((r) => r.id)).toEqual([3]);
  });

  it("组内按入池时间 desc(stage_changed_at 优先、退 created_at)", () => {
    const g = groupPoolRows([
      row({ id: 1, stage: "CANDIDATE", created_at: "2026-07-01" }),
      row({ id: 2, stage: "CANDIDATE", stage_changed_at: "2026-07-05" }),
      row({ id: 3, stage: "CANDIDATE", created_at: "2026-07-03" }),
    ]);
    expect(g.CANDIDATE.map((r) => r.id)).toEqual([2, 3, 1]);
    expect(poolRowTime(row({ stage_changed_at: "a", created_at: "b" }))).toBe("a");
  });
});

describe("poolSourceMeta · 来源徽标映射", () => {
  it("五来源已知映射;未知显原文 neutral;空显 —", () => {
    expect(poolSourceMeta("SCREENER")).toEqual({ label: "选股", tone: "brand" });
    expect(poolSourceMeta("event").label).toBe("事件"); // 大小写容错
    expect(poolSourceMeta("X_NEW").label).toBe("X_NEW");
    expect(poolSourceMeta(null).label).toBe("—");
  });
});

describe("buildWatchlistPatch · PATCH body 组装(仅归档/改 note·K-1)", () => {
  it("归档 → {stage:ARCHIVED};改 note → {note trim};组合与空", () => {
    expect(buildWatchlistPatch({ archive: true })).toEqual({ stage: "ARCHIVED" });
    expect(buildWatchlistPatch({ note: " 回踩确认 " })).toEqual({ note: "回踩确认" });
    expect(buildWatchlistPatch({ archive: true, note: "x" })).toEqual({ stage: "ARCHIVED", note: "x" });
    expect(buildWatchlistPatch({})).toEqual({});
  });
});
