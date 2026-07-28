import { describe, it, expect } from "vitest";
import { defaultAccountId, resolvePortfolioAccount } from "./usePortfolioParams";

describe("defaultAccountId · FE-BUG-ACCT(默认账户与 Header 视觉同源)", () => {
  it("is_default 优先(即使不在首位)", () => {
    expect(defaultAccountId([{ id: 1 }, { id: 2, is_default: true }])).toBe("2");
  });
  it("无 is_default → 退第一个", () => {
    expect(defaultAccountId([{ id: 7 }, { id: 8 }])).toBe("7");
  });
  it("空列表 / 未载 → undefined(不造假账户)", () => {
    expect(defaultAccountId([])).toBeUndefined();
    expect(defaultAccountId(undefined)).toBeUndefined();
  });
  it("id 数值 → 串化(URL 参数形)", () => {
    expect(defaultAccountId([{ id: 42, is_default: true }])).toBe("42");
  });
});

describe("resolvePortfolioAccount · 当前用户账户白名单", () => {
  const accounts = [{ id: 1, is_default: true }, { id: 2 }];

  it("合法非默认 URL 原样保留", () => {
    expect(resolvePortfolioAccount(accounts, "2")).toEqual({ accountId: "2", urlAccountInvalid: false, accountReady: true });
  });

  it("无 URL 继续走 is_default → 首行", () => {
    expect(resolvePortfolioAccount(accounts, null)).toEqual({ accountId: "1", urlAccountInvalid: false, accountReady: true });
  });

  it.each(["", "abc", "-1", "999", "2.0"])("畸形/不存在 URL %j 只展示默认但保持未就绪", (urlAccount) => {
    expect(resolvePortfolioAccount(accounts, urlAccount)).toEqual({ accountId: "1", urlAccountInvalid: true, accountReady: false });
  });

  it("零账户将任意 URL 标为失效且不造默认账户", () => {
    expect(resolvePortfolioAccount([], "7")).toEqual({ accountId: undefined, urlAccountInvalid: true, accountReady: false });
  });
});
