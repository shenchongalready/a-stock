import type { ReactNode } from "react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, renderHook, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import {
  useConfirmTradePlan,
  useCreateTradePlan,
  useLinkTrade,
  useSaveTradePlan,
  useUpdateTradePlan,
} from "./decision";

const toastSpies = vi.hoisted(() => ({ success: vi.fn(), error: vi.fn() }));
vi.mock("sonner", () => ({ toast: toastSpies }));

const linkBase = {
  id: 11,
  ts_code: "600519.SH",
  stock_name: "贵州茅台",
  direction: "BUY",
  plan_price: 1680,
  stop_loss_price: 1600,
  take_profit_price: 1850,
  filled_shares: 40,
  fill_count: 1,
  simulated_pnl: null,
  simulated_return_ratio: null,
  citations: [],
};

function json(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
}

function makeHarness() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } });
  const wrapper = ({ children }: { children: ReactNode }) => (
    <QueryClientProvider client={client}>{children}</QueryClientProvider>
  );
  return { client, wrapper };
}

describe("trade plan mutations · transport 前状态守卫", () => {
  afterEach(() => {
    vi.unstubAllGlobals();
    vi.clearAllMocks();
  });

  it("误调用六态与未知/缺失状态时 fail-closed，四类 transport 写请求均为 0", async () => {
    const fetchSpy = vi.fn();
    vi.stubGlobal("fetch", fetchSpy);
    const { wrapper } = makeHarness();
    const { result } = renderHook(() => ({
      confirm: useConfirmTradePlan(),
      save: useSaveTradePlan(),
      update: useUpdateTradePlan(),
      link: useLinkTrade(),
    }), { wrapper });

    await act(async () => {
      for (const currentStatus of ["ACTIVE", "QUEUED", "FILLED", "EXPIRED", "ABANDONED", "UNKNOWN", undefined]) {
        await expect(result.current.confirm.mutateAsync({ id: 1, currentStatus })).rejects.toThrow("当前计划状态不允许此操作");
        await expect(result.current.save.mutateAsync({ id: 1, currentStatus })).rejects.toThrow("当前计划状态不允许此操作");
      }
      for (const currentStatus of ["FILLED", "EXPIRED", "ABANDONED", "UNKNOWN", undefined]) {
        await expect(result.current.update.mutateAsync({ id: 1, currentStatus, patch: { rationale: "blocked" } })).rejects.toThrow("当前计划状态不允许此操作");
      }
      for (const currentStatus of ["DRAFT", "FILLED", "EXPIRED", "ABANDONED", "UNKNOWN", undefined]) {
        await expect(result.current.link.mutateAsync({ id: 1, currentStatus, trade_id: 340 })).rejects.toThrow("当前计划状态不允许此操作");
      }
    });

    expect(fetchSpy).not.toHaveBeenCalled();
  });

  it("DRAFT/ACTIVE/QUEUED 均拒绝运行时 status patch，非法状态流转 PATCH 为 0", async () => {
    const fetchSpy = vi.fn();
    vi.stubGlobal("fetch", fetchSpy);
    const { wrapper } = makeHarness();
    const { result } = renderHook(() => useUpdateTradePlan(), { wrapper });
    const attempts = [
      { currentStatus: "DRAFT", status: "FILLED" },
      { currentStatus: "ACTIVE", status: "ACTIVE" },
      { currentStatus: "ACTIVE", status: "ABANDONED" },
      { currentStatus: "QUEUED", status: "EXPIRED" },
    ];

    await act(async () => {
      for (const attempt of attempts) {
        const request = Reflect.apply(result.current.mutateAsync, undefined, [{
          id: 11,
          currentStatus: attempt.currentStatus,
          patch: { status: attempt.status },
        }]);
        await expect(request).rejects.toThrow("计划调整不允许修改状态");
      }
    });

    expect(fetchSpy).not.toHaveBeenCalled();
  });

  it("DRAFT/ACTIVE/QUEUED 的价格或理由调整仍各发送一笔无 status PATCH", async () => {
    const requests: Array<{ method: string; body: unknown }> = [];
    vi.stubGlobal("fetch", vi.fn(async (_input: RequestInfo | URL, init?: RequestInit) => {
      requests.push({ method: init?.method ?? "GET", body: init?.body ? JSON.parse(String(init.body)) : null });
      return json({ id: 11 });
    }));
    const { client, wrapper } = makeHarness();
    const invalidate = vi.spyOn(client, "invalidateQueries");
    const { result } = renderHook(() => useUpdateTradePlan(), { wrapper });

    await act(async () => {
      await result.current.mutateAsync({ id: 11, currentStatus: "DRAFT", patch: { plan_price: 1688 } });
      await result.current.mutateAsync({ id: 11, currentStatus: "ACTIVE", patch: { rationale: "继续观察" } });
      await result.current.mutateAsync({ id: 11, currentStatus: "QUEUED", patch: { stop_loss_price: 1620 } });
    });

    expect(requests).toEqual([
      { method: "PATCH", body: { plan_price: 1688 } },
      { method: "PATCH", body: { rationale: "继续观察" } },
      { method: "PATCH", body: { stop_loss_price: 1620 } },
    ]);
    expect(invalidate.mock.calls.map(([filters]) => filters)).toEqual([
      { queryKey: ["trade-plans"] }, { queryKey: ["decision-journal"] },
      { queryKey: ["trade-plans"] }, { queryKey: ["decision-journal"] },
      { queryKey: ["trade-plans"] }, { queryKey: ["decision-journal"] },
    ]);
  });

  it("create 成功只发原有一 POST，并按固定顺序失效计划与日志", async () => {
    const fetchSpy = vi.fn(async () => json({ id: 12 }));
    vi.stubGlobal("fetch", fetchSpy);
    const { client, wrapper } = makeHarness();
    const invalidate = vi.spyOn(client, "invalidateQueries");
    const { result } = renderHook(() => useCreateTradePlan(), { wrapper });
    await act(async () => {
      await result.current.mutateAsync({ ts_code: "600519.SH", direction: "BUY", source_report_id: 9 });
    });
    expect(fetchSpy).toHaveBeenCalledTimes(1);
    expect(invalidate.mock.calls.map(([filters]) => filters)).toEqual([
      { queryKey: ["trade-plans"] }, { queryKey: ["decision-journal"] },
    ]);
  });

  it("40/100 与重复同 fill 均保持 QUEUED；再补 60 才 FILLED，每次一 POST 与两族失效", async () => {
    const requests: Array<{ method: string; body: unknown }> = [];
    vi.stubGlobal("fetch", vi.fn(async (_input: RequestInfo | URL, init?: RequestInit) => {
      const body = init?.body ? JSON.parse(String(init.body)) as { trade_id: number } : { trade_id: 0 };
      requests.push({ method: init?.method ?? "GET", body });
      return body.trade_id === 360
        ? json({ ...linkBase, status: "FILLED", filled_shares: 100, fill_count: 2 })
        : json({ ...linkBase, status: "QUEUED", filled_shares: 40, fill_count: 1 });
    }));
    const { client, wrapper } = makeHarness();
    const invalidate = vi.spyOn(client, "invalidateQueries");
    const { result } = renderHook(() => useLinkTrade(), { wrapper });

    await act(async () => {
      await result.current.mutateAsync({ id: 11, currentStatus: "ACTIVE", trade_id: 340 });
      await result.current.mutateAsync({ id: 11, currentStatus: "QUEUED", trade_id: 340 });
      await result.current.mutateAsync({ id: 11, currentStatus: "QUEUED", trade_id: 360 });
    });

    expect(requests).toEqual([
      { method: "POST", body: { trade_id: 340 } },
      { method: "POST", body: { trade_id: 340 } },
      { method: "POST", body: { trade_id: 360 } },
    ]);
    expect(toastSpies.success.mock.calls).toEqual([
      ["已回填部分成交，计划仍待成交"],
      ["已回填部分成交，计划仍待成交"],
      ["累计成交完成"],
    ]);
    const keys = invalidate.mock.calls.map(([filters]) => (filters as { queryKey: string[] }).queryKey);
    expect(keys).toEqual([
      ["trade-plans"], ["decision-journal"],
      ["trade-plans"], ["decision-journal"],
      ["trade-plans"], ["decision-journal"],
    ]);
  });

  it("link 响应非法状态或累计字段损坏时进入错误态，不成功 toast、不失效", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => json({ ...linkBase, status: "QUEUED", fill_count: 1.5 })));
    const { client, wrapper } = makeHarness();
    const invalidate = vi.spyOn(client, "invalidateQueries");
    const { result } = renderHook(() => useLinkTrade(), { wrapper });

    await act(async () => {
      await expect(result.current.mutateAsync({ id: 11, currentStatus: "ACTIVE", trade_id: 340 })).rejects.toThrow("响应数据格式异常");
    });
    await waitFor(() => expect(result.current.isError).toBe(true));
    expect(toastSpies.success).not.toHaveBeenCalled();
    expect(toastSpies.error).toHaveBeenCalledWith("成交回填失败");
    expect(invalidate).not.toHaveBeenCalled();
  });
});
