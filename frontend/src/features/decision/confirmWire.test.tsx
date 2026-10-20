import { describe, it, expect, vi, afterEach } from "vitest";
import type { ReactNode } from "react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { renderHook, waitFor } from "@testing-library/react";
import { useSaveTradePlan } from "@/api/hooks/decision";
import { confirmSimulateSchema } from "@/api/schemas/decision";
import { confirmSimulateOkFixture, confirmSimulateWarnFixture } from "@/api/msw/decision-fixtures";
import { journalWriteGate } from "./ConfirmSimulateResult";

const ok = confirmSimulateSchema.parse(confirmSimulateOkFixture);
const warn = confirmSimulateSchema.parse(confirmSimulateWarnFixture);
const block = confirmSimulateSchema.parse({ ...confirmSimulateWarnFixture, verdict: "block" });

describe("journalWriteGate · 写入按钮前端 gate(FE-HANDOFF-044 ③:confirm advisory·block 禁写入)", () => {
  it("未跑模拟校验(result=undefined)→ 禁用 + 引导文案", () => {
    const g = journalWriteGate(undefined);
    expect(g.disabled).toBe(true);
    expect(g.title).toBe("先跑模拟校验");
  });
  it("verdict=block → 禁用 + 阻断文案(不发写请求)", () => {
    const g = journalWriteGate(block);
    expect(g.disabled).toBe(true);
    expect(g.title).toContain("校验阻断");
  });
  it("verdict=ok / warn → 可点(warn 仅提示不拦)", () => {
    expect(journalWriteGate(ok)).toEqual({ disabled: false });
    expect(journalWriteGate(warn)).toEqual({ disabled: false });
  });
});

describe("useSaveTradePlan · 写入=独立第二步 PATCH finalize(confirm 纯读零写)", () => {
  afterEach(() => vi.unstubAllGlobals());

  function stubFetch(status = 200, body: unknown = { id: 11 }) {
    const calls: Array<{ url: string; method: string; body: unknown }> = [];
    vi.stubGlobal(
      "fetch",
      vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
        calls.push({ url: String(input), method: init?.method ?? "GET", body: init?.body ? JSON.parse(String(init.body)) : null });
        return new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
      }),
    );
    return calls;
  }

  function makeWrapper(qc: QueryClient) {
    return ({ children }: { children: ReactNode }) => <QueryClientProvider client={qc}>{children}</QueryClientProvider>;
  }

  it("PATCH /trade-plans/{id} + status:ACTIVE + 三价体(★列名坑:plan_price 非 price)·成功后 invalidate 三键", async () => {
    const calls = stubFetch();
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const spy = vi.spyOn(qc, "invalidateQueries");
    const { result } = renderHook(() => useSaveTradePlan(), { wrapper: makeWrapper(qc) });
    result.current.mutate({ id: 11, currentStatus: "DRAFT", price: 1700, stop_loss: 1600, take_profit: 1850 });
    await waitFor(() => expect(result.current.isSuccess).toBe(true));

    expect(calls).toHaveLength(1);
    expect(calls[0].method).toBe("PATCH");
    expect(calls[0].url).toContain("/api/trade-plans/11");
    // status 必须显式离开 DRAFT(→ACTIVE)才触发 advance_stage_safely(DECIDED) 联动(写流程终态)。
    expect(calls[0].body).toEqual({ status: "ACTIVE", plan_price: 1700, stop_loss_price: 1600, take_profit_price: 1850 });
    // confirm 纯读不 invalidate(FE-HANDOFF-044 ①);闭环刷新全在写入步。
    expect(spy.mock.calls.map(([filters]) => filters)).toEqual([
      { queryKey: ["trade-plans"] },
      { queryKey: ["decision-journal"] },
      { queryKey: ["watchlist"] },
    ]);
  });

  it("空价缺省 → null 显式落体(不 undefined 丢字段)·status 恒带", async () => {
    const calls = stubFetch();
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const { result } = renderHook(() => useSaveTradePlan(), { wrapper: makeWrapper(qc) });
    result.current.mutate({ id: 12, currentStatus: "DRAFT" });
    await waitFor(() => expect(result.current.isSuccess).toBe(true));
    expect(calls[0].body).toEqual({ status: "ACTIVE", plan_price: null, stop_loss_price: null, take_profit_price: null });
  });
});
