import { describe, it, expect } from "vitest";
import { indexName } from "./indexName";

describe("indexName · FE-QA-BENCHNAME(ts_code → 人读名)", () => {
  it("已知指数 → 中文名(大小写不敏感)", () => {
    expect(indexName("000300.SH")).toBe("沪深300");
    expect(indexName("000300.sh")).toBe("沪深300");
    expect(indexName("399006.SZ")).toBe("创业板指");
    expect(indexName("000688.SH")).toBe("科创50");
  });
  it("未知非空 ts_code → 原样返回(不伪造名)", () => {
    expect(indexName("000985.CSI")).toBe("000985.CSI");
  });
  it("空/null → undefined(交调用方兜底)", () => {
    expect(indexName(null)).toBeUndefined();
    expect(indexName("")).toBeUndefined();
    expect(indexName("  ")).toBeUndefined();
  });
});
