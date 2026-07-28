import { describe, it, expect } from "vitest";
import { DASH, formatPrice, formatPct, formatLargeNumber, formatCode, formatMinuteTime } from "./format";

describe("formatPrice", () => {
  it("固定两位小数 + 千分位", () => {
    expect(formatPrice(1234.5)).toBe("1,234.50");
  });
  it("null / undefined / NaN → 破折号", () => {
    expect(formatPrice(null)).toBe(DASH);
    expect(formatPrice(undefined)).toBe(DASH);
    expect(formatPrice(NaN)).toBe(DASH);
  });
  it("0 显示 0 不显破折号", () => {
    expect(formatPrice(0)).toBe("0.00");
  });
});

describe("formatPct", () => {
  it("percent 模式:5.12 → +5.12%", () => {
    expect(formatPct(5.12, { mode: "percent" })).toBe("+5.12%");
  });
  it("ratio 模式:0.0512 → +5.12%", () => {
    expect(formatPct(0.0512, { mode: "ratio" })).toBe("+5.12%");
  });
  it("负数带负号、不加正号", () => {
    expect(formatPct(-3.2, { mode: "percent" })).toBe("-3.20%");
  });
  it("缺失 → 破折号", () => {
    expect(formatPct(null, { mode: "percent" })).toBe(DASH);
  });
});

describe("formatLargeNumber", () => {
  it("亿级", () => {
    expect(formatLargeNumber(123_456_789)).toBe("1.23亿");
  });
  it("万级", () => {
    expect(formatLargeNumber(56_789)).toBe("5.68万");
  });
  it("负数保号", () => {
    expect(formatLargeNumber(-200_000_000)).toBe("-2.00亿");
  });
  it("缺失 → 破折号", () => {
    expect(formatLargeNumber(undefined)).toBe(DASH);
  });
  it("FE-CONSUME-056:fund-flow 切元后典型量级(原万元值 ×1e4)自动进档,不显 9 位裸数", () => {
    // 主力净额 1.25 亿元(切元前 12500 万元)/ 净流出 -360 万元——kind="large" 直接吃元值。
    expect(formatLargeNumber(125_000_000)).toBe("1.25亿");
    expect(formatLargeNumber(-3_600_000)).toBe("-360.00万");
  });
});

describe("formatCode", () => {
  it("去交易所后缀", () => {
    expect(formatCode("600519.SH")).toBe("600519");
  });
  it("缺失 → 破折号", () => {
    expect(formatCode(null)).toBe(DASH);
  });
});

describe("formatMinuteTime · A1 微秒时间戳 → 分钟级", () => {
  it("纯时间(含微秒)→ HH:MM", () => {
    expect(formatMinuteTime("10:15:27.347334")).toBe("10:15");
    expect(formatMinuteTime("09:30:00")).toBe("09:30");
    expect(formatMinuteTime("09:30")).toBe("09:30");
  });
  it("ISO 带日期(T/空格)→ MM-DD HH:MM", () => {
    expect(formatMinuteTime("2026-07-10T10:15:27.347334")).toBe("07-10 10:15");
    expect(formatMinuteTime("2026-07-10 09:00:00")).toBe("07-10 09:00");
  });
  it("空 → 破折号;不可解析原样返回(不伪造)", () => {
    expect(formatMinuteTime(null)).toBe("—");
    expect(formatMinuteTime("")).toBe("—");
    expect(formatMinuteTime("盘后")).toBe("盘后");
  });
});
