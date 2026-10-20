import type { ReactNode } from "react";
import { QueryClient, QueryClientProvider, useQuery } from "@tanstack/react-query";
import { act, renderHook, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import {
  SYMBOL_TERMINAL_RECOVERY_DELAY_MS,
  isRecoverableStockAnalysisStatus,
  stockAnalysisFailureMessage,
  useStockAnalysisTerminalRecovery,
} from "./symbolAnalysis";

const FAILED_INPUT = {
  originCode: "600519.SH",
  originScope: "stock-analysis:600519.SH",
  taskId: 5101,
  taskStatus: "failed",
};

function createHarness() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false, gcTime: Infinity } } });
  let watchlistGets = 0;
  let actionGets = 0;
  const wrapper = ({ children }: { children: ReactNode }) => (
    <QueryClientProvider client={client}>{children}</QueryClientProvider>
  );
  const useHarness = (input: Parameters<typeof useStockAnalysisTerminalRecovery>[0]) => {
    useQuery({ queryKey: ["watchlist", null], queryFn: async () => { watchlistGets += 1; return []; }, staleTime: Infinity });
    useQuery({ queryKey: ["action-queue", "grouped"], queryFn: async () => { actionGets += 1; return {}; }, staleTime: Infinity });
    return useStockAnalysisTerminalRecovery(input);
  };
  return { client, wrapper, useHarness, counts: () => ({ watchlistGets, actionGets }) };
}

async function primeHarness() {
  const harness = createHarness();
  type Input = Parameters<typeof useStockAnalysisTerminalRecovery>[0];
  const rendered = renderHook(({ input }: { input: Input }) => harness.useHarness(input), {
    wrapper: harness.wrapper,
    initialProps: { input: { ...FAILED_INPUT, taskStatus: "running" } as Input },
  });
  await waitFor(() => expect(harness.counts()).toEqual({ watchlistGets: 1, actionGets: 1 }));
  vi.useFakeTimers();
  return { ...harness, rendered };
}

describe("stock analysis terminal recovery · K-26", () => {
  afterEach(() => {
    vi.useRealTimers();
  });

  it("只认服务端明确失败别名；客户端错误、running/timeout 与成功均不触发", () => {
    for (const status of ["failed", "error", "cancelled", "canceled"]) {
      expect(isRecoverableStockAnalysisStatus(status)).toBe(true);
    }
    for (const status of [null, undefined, "", "running", "queued", "succeeded", "success"]) {
      expect(isRecoverableStockAnalysisStatus(status)).toBe(false);
    }
    expect(stockAnalysisFailureMessage(true, "  风险模型缺失  ")).toBe("风险模型缺失");
    expect(stockAnalysisFailureMessage(true, null)).toBe("分析未完成，请重试");
    expect(stockAnalysisFailureMessage(true, null, "cancelled")).toBe("分析任务已取消");
    expect(stockAnalysisFailureMessage(false, "旧错误")).toBeNull();
  });

  it("10m29s 零生命周期 GET，10m30s 两族活跃 key 各重取一次，继续推进不重复", async () => {
    const { rendered, counts } = await primeHarness();
    rendered.rerender({ input: FAILED_INPUT });
    expect(vi.getTimerCount()).toBe(1);

    await act(async () => vi.advanceTimersByTimeAsync(SYMBOL_TERMINAL_RECOVERY_DELAY_MS - 1_000));
    expect(counts()).toEqual({ watchlistGets: 1, actionGets: 1 });
    await act(async () => vi.advanceTimersByTimeAsync(1_000));
    expect(counts()).toEqual({ watchlistGets: 2, actionGets: 2 });
    await act(async () => vi.advanceTimersByTimeAsync(SYMBOL_TERMINAL_RECOVERY_DELAY_MS * 2));
    expect(counts()).toEqual({ watchlistGets: 2, actionGets: 2 });
    expect(vi.getTimerCount()).toBe(0);
  });

  it.each(["failed", "error", "cancelled", "canceled"])("%s 终态均只安排一次恢复", async (taskStatus) => {
    const { rendered, counts } = await primeHarness();
    rendered.rerender({ input: { ...FAILED_INPUT, taskStatus } });
    rendered.rerender({ input: { ...FAILED_INPUT, taskStatus } });
    expect(vi.getTimerCount()).toBe(1);
    await act(async () => vi.advanceTimersByTimeAsync(SYMBOL_TERMINAL_RECOVERY_DELAY_MS));
    expect(counts()).toEqual({ watchlistGets: 2, actionGets: 2 });
  });

  it.each([
    ["新 task", { ...FAILED_INPUT, taskId: 5102, taskStatus: "running" }],
    ["切 code/scope", { ...FAILED_INPUT, originCode: "000001.SZ", originScope: "stock-analysis:000001.SZ", taskStatus: "running" }],
    ["任务成功", { ...FAILED_INPUT, taskStatus: "succeeded" }],
    ["task 网络/解析错误", { ...FAILED_INPUT, taskStatus: null }],
    ["45 拍客户端超时", { ...FAILED_INPUT, taskStatus: "running" }],
  ])("%s 会清除旧恢复 timer", async (_label, nextInput) => {
    const { rendered, counts } = await primeHarness();
    rendered.rerender({ input: FAILED_INPUT });
    expect(vi.getTimerCount()).toBe(1);
    rendered.rerender({ input: nextInput });
    expect(vi.getTimerCount()).toBe(0);
    await act(async () => vi.advanceTimersByTimeAsync(SYMBOL_TERMINAL_RECOVERY_DELAY_MS));
    expect(counts()).toEqual({ watchlistGets: 1, actionGets: 1 });
  });

  it("A→B→A 与卸载都不保活旧 timer", async () => {
    const { rendered, counts } = await primeHarness();
    rendered.rerender({ input: FAILED_INPUT });
    rendered.rerender({ input: { ...FAILED_INPUT, originCode: "000001.SZ", originScope: "stock-analysis:000001.SZ", taskStatus: "running" } });
    rendered.rerender({ input: { ...FAILED_INPUT, taskStatus: "running" } });
    expect(vi.getTimerCount()).toBe(0);

    rendered.rerender({ input: FAILED_INPUT });
    expect(vi.getTimerCount()).toBe(1);
    rendered.unmount();
    expect(vi.getTimerCount()).toBe(0);
    await act(async () => vi.advanceTimersByTimeAsync(SYMBOL_TERMINAL_RECOVERY_DELAY_MS));
    expect(counts()).toEqual({ watchlistGets: 1, actionGets: 1 });
  });
});
