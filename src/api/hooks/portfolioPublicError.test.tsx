import type { ReactNode } from "react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, renderHook } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { assertNoSensitiveState } from "@/test/sensitiveStateAudit";
import { useAddCashFlow, useCreateAccount } from "./portfolio";

const toast = vi.hoisted(() => ({ success: vi.fn(), error: vi.fn() }));
vi.mock("sonner", () => ({ toast }));

function json(body: unknown, status: number) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

function harness() {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  });
  const wrapper = ({ children }: { children: ReactNode }) => (
    <QueryClientProvider client={client}>{children}</QueryClientProvider>
  );
  return { client, wrapper };
}

function consoleSpies() {
  return ["error", "warn", "log"].map((method) =>
    vi.spyOn(console, method as "error").mockImplementation(() => undefined));
}

function expectNoLeak(client: QueryClient, marker: string, spies: ReturnType<typeof consoleSpies>) {
  expect(() => assertNoSensitiveState({
    sensitive: [{ id: "rawDetail", value: marker }],
    queryClient: client,
    extras: {
      toastCalls: toast.error.mock.calls,
      consoleCalls: spies.map((spy) => spy.mock.calls),
    },
  })).not.toThrow();
}

describe("portfolio writes · public error projection", () => {
  afterEach(() => {
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
  });

  it.each([
    [400, "RAW-PATH-/srv/account.py-pseudo-TASK-ERR-ABC", "请求失败，请稍后重试"],
    [409, "RAW-SQL-select-token-account", "请求冲突，请刷新后重试"],
  ])("create account HTTP %i 不驻留原始 detail", async (status, marker, expected) => {
    vi.stubGlobal("fetch", vi.fn(async () => json({ detail: marker }, status)));
    const { client, wrapper } = harness();
    const spies = consoleSpies();
    const { result } = renderHook(() => useCreateAccount(), { wrapper });

    await act(async () => {
      await expect(result.current.mutateAsync({ account_name: "安全测试账户" }))
        .rejects.toThrow(expected);
    });

    expect(toast.error).toHaveBeenCalledWith(expected);
    expectNoLeak(client, marker, spies);
  });

  it.each([
    [422, "RAW-TOKEN-bearer-cash-flow", "请求参数不完整，请检查后重试"],
    [500, "RAW-PROVIDER-trace-cash-flow", "服务暂时不可用，请稍后重试"],
  ])("cash flow HTTP %i 不驻留原始 detail", async (status, marker, expected) => {
    vi.stubGlobal("fetch", vi.fn(async () => json({ detail: marker }, status)));
    const { client, wrapper } = harness();
    const spies = consoleSpies();
    const { result } = renderHook(() => useAddCashFlow(7), { wrapper });

    await act(async () => {
      await expect(result.current.mutateAsync({ flow_type: "入金", flow_date: "2026-07-22", amount: 10 }))
        .rejects.toThrow(expected);
    });

    expect(toast.error).toHaveBeenCalledWith(expected);
    expectNoLeak(client, marker, spies);
  });

  it("合法 TASK-ERR reference 只随固定摘要公开", async () => {
    const reference = `TASK-ERR-${"A".repeat(32)}`;
    const marker = `RAW-PATH-/srv/account.py ${reference}`;
    vi.stubGlobal("fetch", vi.fn(async () => json({ detail: marker }, 500)));
    const { client, wrapper } = harness();
    const spies = consoleSpies();
    const { result } = renderHook(() => useCreateAccount(), { wrapper });

    await act(async () => {
      await expect(result.current.mutateAsync({ account_name: "安全测试账户" }))
        .rejects.toThrow(`服务暂时不可用，请稍后重试（参考编号 ${reference}）`);
    });
    expect(toast.error).toHaveBeenCalledWith(`服务暂时不可用，请稍后重试（参考编号 ${reference}）`);
    expectNoLeak(client, "RAW-PATH-/srv/account.py", spies);
  });
});
