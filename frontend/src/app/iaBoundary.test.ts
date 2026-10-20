import { describe, it, expect } from "vitest";
import { inferTsCode, reportDest, todoDest } from "./iaBoundary";

describe("inferTsCode · ⌘K 输代码开个股(FE-6)", () => {
  it("裸 6 位按首位推断交易所后缀", () => {
    expect(inferTsCode("600519")).toBe("600519.SH"); // 沪主板
    expect(inferTsCode("688981")).toBe("688981.SH"); // 科创
    expect(inferTsCode("900948")).toBe("900948.SH"); // 沪B
    expect(inferTsCode("000001")).toBe("000001.SZ"); // 深主板
    expect(inferTsCode("300750")).toBe("300750.SZ"); // 创业板
    expect(inferTsCode("200596")).toBe("200596.SZ"); // 深B
    expect(inferTsCode("832735")).toBe("832735.BJ"); // 北交
    expect(inferTsCode("430047")).toBe("430047.BJ");
    expect(inferTsCode("920819")).toBe("920819.BJ"); // 920xxx 北交所新段,先于 9→SH
    expect(inferTsCode("900948")).toBe("900948.SH"); // 900 沪B 仍不受 920 分支影响
  });

  it("已带后缀归一化大写;首尾空白容错", () => {
    expect(inferTsCode("600519.sh")).toBe("600519.SH");
    expect(inferTsCode(" 000001.SZ ")).toBe("000001.SZ");
  });

  it("非代码输入不误判(名称/短数字/错后缀 → null)", () => {
    expect(inferTsCode("贵州茅台")).toBeNull();
    expect(inferTsCode("60051")).toBeNull(); // 5 位
    expect(inferTsCode("6005190")).toBeNull(); // 7 位
    expect(inferTsCode("600519.US")).toBeNull();
    expect(inferTsCode("")).toBeNull();
    expect(inferTsCode("100000")).toBeNull(); // 1 开头无对应板
  });
});

describe("reportDest · 研判完成通知 → 个股验证工位(FE-6)", () => {
  it("有标的 → 个股页;无标的(盘前简报类)→ 研报库档案", () => {
    expect(reportDest("600519.SH")).toBe("/s/600519.SH");
    expect(reportDest(null)).toBe("/lab#sec-library");
    expect(reportDest(undefined)).toBe("/lab#sec-library");
    expect(reportDest("")).toBe("/lab#sec-library");
  });
});

describe("todoDest · 待办落点(研判类→个股,其余守决策中心 D-9)", () => {
  it("REPORT_DONE / 研判类 kind 且有标的 → 个股页(前向兼容 K-3)", () => {
    expect(todoDest({ kind: "REPORT_DONE", ts_code: "600519.SH" })).toBe("/s/600519.SH");
    expect(todoDest({ action_type: "研判完成", ts_code: "000001.SZ" })).toBe("/s/000001.SZ");
    expect(todoDest({ source_type: "research_report", ts_code: "300750.SZ" })).toBe("/s/300750.SZ");
  });

  it("研判类但无标的 → 决策中心兜底(不造 /s/undefined)", () => {
    expect(todoDest({ kind: "REPORT_DONE" })).toBe("/decision");
    expect(todoDest({ kind: "REPORT_DONE", ts_code: null })).toBe("/decision");
  });

  it("预警/止盈/止损等动作类(现网存量)→ 决策中心收口", () => {
    expect(todoDest({ kind: "alert", action_type: "预警", ts_code: "600519.SH" })).toBe("/decision");
    expect(todoDest({ action_type: "止盈", ts_code: "000001.SZ" })).toBe("/decision");
    expect(todoDest({})).toBe("/decision");
  });
});
