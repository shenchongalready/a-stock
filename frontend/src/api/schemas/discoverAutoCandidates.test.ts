import { describe, expect, it } from "vitest";
import {
  autoThemeCandidatePageSchema,
  ordinaryThemeSchema,
} from "./discover";

const candidate = {
  id: 51,
  name: "机器人",
  kind: "AUTO",
  status: "ACTIVE",
  member_count: 0,
  avg_pct_chg: null,
};
const page = { rows: [candidate], total: 1, limit: 50, offset: 0 };

describe("K-31 AUTO 候选 strict 信封", () => {
  it("合法整数、零统计与 null 均通过", () => {
    expect(autoThemeCandidatePageSchema.parse(page)).toMatchObject(page);
  });

  it.each([
    ["total", null], ["total", "1"], ["total", true], ["total", -1], ["total", 1.5],
    ["limit", null], ["limit", "50"], ["limit", false], ["limit", 0], ["limit", 101], ["limit", 1.5],
    ["offset", null], ["offset", "0"], ["offset", true], ["offset", -1], ["offset", 1.5],
  ])("拒绝 %s=%j", (field, value) => {
    expect(autoThemeCandidatePageSchema.safeParse({ ...page, [field]: value }).success).toBe(false);
  });

  it.each(["rows", "total", "limit", "offset"])("拒绝缺失键 %s", (field) => {
    const broken = { ...page } as Record<string, unknown>;
    delete broken[field];
    expect(autoThemeCandidatePageSchema.safeParse(broken).success).toBe(false);
  });

  it("拒绝候选统计 coercion 与非 AUTO 行", () => {
    expect(autoThemeCandidatePageSchema.safeParse({ ...page, rows: [{ ...candidate, member_count: "0" }] }).success).toBe(false);
    expect(autoThemeCandidatePageSchema.safeParse({ ...page, rows: [{ ...candidate, avg_pct_chg: "1.2" }] }).success).toBe(false);
    expect(autoThemeCandidatePageSchema.safeParse({ ...page, rows: [{ ...candidate, kind: "SYSTEM" }] }).success).toBe(false);
  });

  it("拒绝超过 UI 固定页大小的 51 行响应", () => {
    expect(autoThemeCandidatePageSchema.safeParse({
      ...page,
      rows: Array.from({ length: 51 }, (_, index) => ({ ...candidate, id: index + 1 })),
      total: 51,
    }).success).toBe(false);
  });

  it("普通 /themes schema 明确拒绝 AUTO", () => {
    expect(ordinaryThemeSchema.safeParse(candidate).success).toBe(false);
    expect(ordinaryThemeSchema.safeParse({ ...candidate, kind: "SYSTEM" }).success).toBe(true);
  });
});
