import type { ReactNode } from "react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { renderHook, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { useMarketBreadth } from "./market";
import { useFactorIcSeries } from "./quant";
import { useReports } from "./reports";

function makeQueryClient() {
  return new QueryClient({ defaultOptions: { queries: { retry: false } } });
}

function makeWrapper(queryClient: QueryClient) {
  return function Wrapper({ children }: { children: ReactNode }) {
    return <QueryClientProvider client={queryClient}>{children}</QueryClientProvider>;
  };
}

function pendingUntilAbort(signal: AbortSignal): Promise<Response> {
  return new Promise((_resolve, reject) => {
    signal.addEventListener("abort", () => reject(signal.reason), { once: true });
  });
}

async function expectUnmountToAbort(useHook: () => unknown) {
  let requestSignal: AbortSignal | undefined;
  vi.stubGlobal(
    "fetch",
    vi.fn((_input: RequestInfo | URL, init?: RequestInit) => {
      if (!(init?.signal instanceof AbortSignal)) throw new Error("fetch signal missing");
      requestSignal = init.signal;
      return pendingUntilAbort(init.signal);
    }),
  );
  const queryClient = makeQueryClient();
  const { unmount } = renderHook(useHook, { wrapper: makeWrapper(queryClient) });

  await waitFor(() => expect(requestSignal).toBeDefined());
  unmount();
  await waitFor(() => expect(requestSignal?.aborted).toBe(true));
  queryClient.clear();
}

afterEach(() => vi.unstubAllGlobals());

describe("query hook signal sweep", () => {
  it("普通无参 GET 在卸载时 abort", async () => {
    await expectUnmountToAbort(() => useMarketBreadth());
  });

  it("带查询参数的 GET 在卸载时 abort", async () => {
    await expectUnmountToAbort(() => useReports({ limit: 1 }));
  });

  it("task 轮询 GET 在卸载时 abort，dispatch POST 不接取消 signal", async () => {
    let taskSignal: AbortSignal | undefined;
    let dispatchSignal: AbortSignal | null | undefined;
    vi.stubGlobal(
      "fetch",
      vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
        const url = String(input instanceof Request ? input.url : input);
        if (url.includes("/quant/factors/bench") && init?.method === "POST") {
          dispatchSignal = init.signal;
          return Promise.resolve(
            new Response(JSON.stringify({ task: { id: 9101 }, dispatch: null }), {
              status: 200,
              headers: { "Content-Type": "application/json" },
            }),
          );
        }
        if (url.includes("/tasks/9101")) {
          if (!(init?.signal instanceof AbortSignal)) throw new Error("task fetch signal missing");
          taskSignal = init.signal;
          return pendingUntilAbort(init.signal);
        }
        throw new Error(`unexpected request: ${url}`);
      }),
    );
    const queryClient = makeQueryClient();
    const { unmount } = renderHook(() => useFactorIcSeries("mom_20", true), {
      wrapper: makeWrapper(queryClient),
    });

    await waitFor(() => expect(taskSignal).toBeDefined());
    unmount();
    await waitFor(() => expect(taskSignal?.aborted).toBe(true));
    expect(dispatchSignal).toBeInstanceOf(AbortSignal);
    expect(dispatchSignal?.aborted).toBe(false);
    queryClient.clear();
  });
});
