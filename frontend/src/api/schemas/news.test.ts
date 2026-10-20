import { describe, it, expect } from "vitest";
import { newsRowSchema } from "./news";

const row = (over: Record<string, unknown> = {}) => ({ id: 1, title: "t", ...over });

describe("newsRowSchema.related_industries · FE-BUG-NEWSIND(串形不再整行掉)", () => {
  it("逗号串(半/全角混用)→ 切分为数组,空段丢弃", () => {
    const r = newsRowSchema.parse(row({ related_industries: "PVDF概念,氟化工概念，锂电池, " }));
    expect(r.related_industries).toEqual(["PVDF概念", "氟化工概念", "锂电池"]);
  });
  it("数组形直穿", () => {
    expect(newsRowSchema.parse(row({ related_industries: ["白酒", "食品饮料"] })).related_industries).toEqual(["白酒", "食品饮料"]);
  });
  it("null/缺省直穿(nullish 不造空数组)", () => {
    expect(newsRowSchema.parse(row({ related_industries: null })).related_industries).toBeNull();
    expect(newsRowSchema.parse(row()).related_industries).toBeUndefined();
  });
});
