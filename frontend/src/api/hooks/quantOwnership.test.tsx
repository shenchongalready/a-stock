import type { ReactNode } from "react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, renderHook, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { deferred } from "@/test/asyncScenario";
import { useFactorIcSeries } from "./quant";

function json(data: unknown, status = 200) {
  return new Response(JSON.stringify(data), { status, headers: { "Content-Type": "application/json" } });
}

function makeWrapper(client: QueryClient) {
  return function Wrapper({ children }: { children: ReactNode }) {
    return <QueryClientProvider client={client}>{children}</QueryClientProvider>;
  };
}

describe("useFactorIcSeries · factor/task 身份归属", () => {
  afterEach(() => vi.unstubAllGlobals());

  it("A dispatch pending 时显式触发 B：各发正确 body/task，A 迟到不覆盖 B，切回 A 只读 A 结果", async () => {
    const dispatchA = deferred<Response>();
    const dispatchB = deferred<Response>();
    const posts: string[] = [];
    const taskGets: string[] = [];
    vi.stubGlobal("fetch", vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input instanceof Request ? input.url : input);
      if (url.includes("/quant/factors/bench") && init?.method === "POST") {
        const factor = (JSON.parse(String(init.body)) as { factor_ids: string[] }).factor_ids[0]!;
        posts.push(factor);
        return factor === "factor_a" ? dispatchA.promise : dispatchB.promise;
      }
      if (url.includes("/tasks/task-a")) {
        taskGets.push("task-a");
        return Promise.resolve(json({ status: "succeeded", result: { factors: [{ factor_id: "factor_a", ic_series: [{ date: "2026-07-01", ic: 0.11 }] }] } }));
      }
      if (url.includes("/tasks/task-b")) {
        taskGets.push("task-b");
        return Promise.resolve(json({ status: "succeeded", result: { factors: [{ factor_id: "factor_b", ic_series: [{ date: "2026-07-02", ic: -0.22 }] }] } }));
      }
      throw new Error(`unexpected request:${url}`);
    }));

    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const view = renderHook(
      ({ factorId }) => useFactorIcSeries(factorId, true),
      { initialProps: { factorId: "factor_a" }, wrapper: makeWrapper(client) },
    );
    await waitFor(() => expect(posts).toEqual(["factor_a"]));

    view.rerender({ factorId: "factor_b" });
    await waitFor(() => expect(posts).toEqual(["factor_a", "factor_b"]));
    await act(async () => { dispatchB.resolve(json({ task: { id: "task-b" }, dispatch: null })); });
    await waitFor(() => expect(view.result.current.data?.factor).toBe("factor_b"));
    expect(view.result.current.data?.points[0]?.ic).toBe(-0.22);
    expect(taskGets).toContain("task-b");

    await act(async () => { dispatchA.resolve(json({ task: { id: "task-a" }, dispatch: null })); });
    expect(view.result.current.data?.factor).toBe("factor_b");
    expect(view.result.current.data?.points[0]?.ic).toBe(-0.22);

    view.rerender({ factorId: "factor_a" });
    await waitFor(() => expect(view.result.current.data?.factor).toBe("factor_a"));
    expect(view.result.current.data?.points[0]?.ic).toBe(0.11);
    expect(taskGets).toContain("task-a");
    expect(posts).toEqual(["factor_a", "factor_b"]);
  });

  it("成功 task 缺目标 factor 时进入错误态，不把首项改名后渲染", async () => {
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input instanceof Request ? input.url : input);
      if (url.includes("/quant/factors/bench") && init?.method === "POST") {
        return json({ task: { id: "task-mismatch" }, dispatch: null });
      }
      if (url.includes("/tasks/task-mismatch")) {
        return json({ status: "succeeded", result: { factors: [{ factor_id: "factor_a", ic_series: [{ date: "2026-07-01", ic: 0.88 }] }] } });
      }
      throw new Error(`unexpected request:${url}`);
    }));

    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const { result } = renderHook(() => useFactorIcSeries("factor_b", true), { wrapper: makeWrapper(client) });
    await waitFor(() => expect(result.current.isError).toBe(true));
    expect(result.current.data).toBeUndefined();
  });

  it("精确 task 返回 failed 时保持错误态且不渲结果", async () => {
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input instanceof Request ? input.url : input);
      if (url.includes("/quant/factors/bench") && init?.method === "POST") {
        return json({ task: { id: "task-failed" }, dispatch: null });
      }
      if (url.includes("/tasks/task-failed")) {
        return json({ status: "failed", result: { factors: [] } });
      }
      throw new Error(`unexpected request:${url}`);
    }));

    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const { result } = renderHook(() => useFactorIcSeries("factor_a", true), { wrapper: makeWrapper(client) });
    await waitFor(() => expect(result.current.isError).toBe(true));
    expect(result.current.data).toBeUndefined();
  });
});
