import { describe, expect, it } from "vitest";
import { isLivePricedQuote, parseQuoteTime, quoteStatusPresentation } from "./quoteStatus";
import { realtimeQuoteSchema } from "./schemas/quotes";

describe("quoteStatusPresentation", () => {
  const afternoon = new Date("2026-07-20T14:59:30+08:00");
  const liveContext = { now: afternoon, session: "open" as const, quoteTime: "2026-07-20T14:59:00" };

  it.each([
    ["OK", 10, "live", "实时", true, true],
    ["SUSPENDED", 10, "suspended", "停牌", false, true],
    ["NOT_FOUND", null, "notFound", "暂无行情", false, false],
    ["ERROR:UPSTREAM_TIMEOUT", 10, "error", "行情异常", false, false],
    ["VENDOR_NEW_STATE", 10, "unknown", "状态未知", false, false],
  ] as const)("%s → %s", (status, price, kind, label, live, showValues) => {
    expect(quoteStatusPresentation(status, price, liveContext)).toEqual({ kind, label, live, pulse: live, showValues });
  });

  it.each([0, -1, Number.NaN, Number.POSITIVE_INFINITY])("OK + 无效价 %s → 行情异常且不展示", (price) => {
    expect(quoteStatusPresentation("OK", price, liveContext)).toEqual({
      kind: "error",
      label: "行情异常",
      live: false,
      pulse: false,
      showValues: false,
    });
    expect(isLivePricedQuote({ status: "OK", price, quote_time: liveContext.quoteTime }, liveContext)).toBe(false);
  });

  it("SUSPENDED 仅有限正价可展示冻结值，始终不 pulse", () => {
    expect(quoteStatusPresentation("SUSPENDED", 10)).toMatchObject({ label: "停牌", pulse: false, showValues: true });
    expect(quoteStatusPresentation("SUSPENDED", 0)).toMatchObject({ label: "停牌", pulse: false, showValues: false });
    expect(quoteStatusPresentation("SUSPENDED", -10)).toMatchObject({ label: "停牌", pulse: false, showValues: false });
  });

  it.each([
    "2026-07-20T14:59:00",
    "2026-07-20T14:59:00+08:00",
    "2026-07-20T06:59:00Z",
  ])("下午窗口接受 offsetless/offset/Z 真时点 %s", (quoteTime) => {
    expect(quoteStatusPresentation("OK", 10, { now: afternoon, session: "open", quoteTime })).toMatchObject({
      kind: "live", label: "实时", pulse: true, showValues: true,
    });
  });

  it.each([
    ["2026-07-19T14:59:00", "open", "最新价"],
    ["2026-07-20T15:00:00", "open", "最新价"],
    ["坏时点", "open", "最新价"],
    ["2026-02-30T14:59:00+08:00", "open", "最新价"],
    [null, "open", "最新价"],
    ["2026-07-20T11:29:00", "lunch", "最新价"],
    ["2026-07-20T14:59:00", "after-hours", "收盘价"],
    ["2026-07-17T14:59:00", "weekend", "收盘价"],
  ] as const)("非当前窗口 %s/%s 降 neutral 并保留价格", (quoteTime, session, label) => {
    const now = session === "lunch"
      ? new Date("2026-07-20T12:00:00+08:00")
      : session === "weekend"
        ? new Date("2026-07-25T10:00:00+08:00")
        : afternoon;
    expect(quoteStatusPresentation("OK", 10, { now, session, quoteTime })).toEqual({
      kind: "latest", label, live: false, pulse: false, showValues: true,
    });
  });

  it("竞价、上午和下午只接受各自当前窗口", () => {
    expect(quoteStatusPresentation("OK", 10, {
      now: new Date("2026-07-20T09:20:00+08:00"), session: "pre-open", quoteTime: "2026-07-20T09:16:00",
    }).live).toBe(true);
    expect(quoteStatusPresentation("OK", 10, {
      now: new Date("2026-07-20T10:00:00+08:00"), session: "open", quoteTime: "2026-07-20T09:29:59",
    }).live).toBe(false);
    expect(quoteStatusPresentation("OK", 10, {
      now: afternoon, session: "open", quoteTime: "2026-07-20T11:29:59",
    }).live).toBe(false);
  });

  it.each(["2026-02-30T14:59:00+08:00", "2026-07-20T25:00:00", "", "2026-07-20"])("坏 quote_time %s 严格拒绝", (value) => {
    expect(parseQuoteTime(value)).toBeNull();
  });

  it("realtime schema 要求 status，并接正式涨跌停价", () => {
    const parsed = realtimeQuoteSchema.parse({
      ts_code: "600519.SH",
      status: "OK",
      limit_up: 1848,
      limit_down: 1512,
    });
    expect(parsed.limit_up).toBe(1848);
    expect(parsed.limit_down).toBe(1512);
    expect(realtimeQuoteSchema.safeParse({ ts_code: "600519.SH" }).success).toBe(false);
  });
});
