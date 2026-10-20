import { describe, it, expect } from "vitest";
import { accountOverviewSchema } from "./accounts";

describe("accountOverviewSchema · today_pnl_coverage 对象(批1-fix P0 回归守卫)", () => {
  it("today_pnl_coverage 为对象 {covered,total} 时整个 overview 仍解析成功、字段保真", () => {
    // 批1 曾用 num → 真后端返对象 → coerce NaN → finite 失败 → 整 overview parse 崩回退 fallback、KPI 全丢。
    const r = accountOverviewSchema.safeParse({
      total_assets: 1284500,
      floating_pnl: 4820,
      top1_weight: 0.77,
      hhi: 0.14,
      today_pnl: 1860,
      today_pnl_coverage: { covered: 2, total: 2 },
    });
    expect(r.success).toBe(true);
    if (r.success) {
      // 关键:coverage 是对象时,其余真数据没被回退掉。
      expect(r.data.total_assets).toBe(1284500);
      expect(r.data.floating_pnl).toBe(4820);
      expect(r.data.top1_weight).toBe(0.77);
      expect(r.data.today_pnl).toBe(1860);
      expect(r.data.today_pnl_coverage).toEqual({ covered: 2, total: 2 });
    }
  });

  it("today_pnl_coverage 缺省 / null 也不崩", () => {
    expect(accountOverviewSchema.safeParse({ total_assets: 100 }).success).toBe(true);
    expect(accountOverviewSchema.safeParse({ total_assets: 100, today_pnl_coverage: null }).success).toBe(true);
  });
});
