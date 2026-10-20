import { act, renderHook } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { deferred, observeUnhandledRejections } from "@/test/asyncScenario";
import { useOwnedAsyncAction } from "./useOwnedAsyncAction";

describe("useOwnedAsyncAction", () => {
  it("同代次只让最新 request token 结算，并保持当前 pending", async () => {
    const first = deferred<string>();
    const second = deferred<string>();
    const settled: string[] = [];
    const hook = renderHook(() => useOwnedAsyncAction({ scope: "create", generation: 1 }));
    act(() => {
      void hook.result.current.run(() => first.promise, { onSuccess: () => settled.push("first"), onSettled: () => settled.push("first-settled") });
      void hook.result.current.run(() => second.promise, { onSuccess: () => settled.push("second"), onSettled: () => settled.push("second-settled") });
    });
    expect(hook.result.current.pending).toBe(true);
    await act(async () => { first.resolve("old"); await first.promise; });
    expect(settled).toEqual([]);
    expect(hook.result.current.pending).toBe(true);
    await act(async () => { second.resolve("new"); await second.promise; });
    expect(settled).toEqual(["second", "second-settled"]);
    expect(hook.result.current.pending).toBe(false);
  });

  it.each(["resolve", "reject"] as const)("A→B→A 时旧 A %s 对新 A 全零副作用", async (outcome) => {
    const oldA = deferred<string>();
    const newA = deferred<string>();
    const effects = vi.fn();
    const { result, rerender } = renderHook(
      ({ scope, generation }) => useOwnedAsyncAction({ scope, generation }),
      { initialProps: { scope: "A", generation: 1 } },
    );
    act(() => { void result.current.run(() => oldA.promise, { onSuccess: effects, onError: effects, onSettled: effects }); });
    rerender({ scope: "B", generation: 2 });
    rerender({ scope: "A", generation: 3 });
    act(() => { void result.current.run(() => newA.promise, { onSuccess: effects, onSettled: effects }); });
    await act(async () => {
      if (outcome === "resolve") oldA.resolve("old"); else oldA.reject(new Error("old"));
      await oldA.promise.catch(() => undefined);
    });
    expect(effects).not.toHaveBeenCalled();
    expect(result.current.pending).toBe(true);
    await act(async () => { newA.resolve("new"); await newA.promise; });
    expect(effects).toHaveBeenCalledTimes(2);
    expect(result.current.pending).toBe(false);
  });

  it("同 identity 关闭重开以 generation 隔离，旧拒绝不产生未处理 rejection", async () => {
    const old = deferred<void>();
    const current = deferred<void>();
    const onError = vi.fn();
    const unhandled = observeUnhandledRejections();
    const { result, rerender, unmount } = renderHook(
      ({ generation }) => useOwnedAsyncAction({ scope: "create", generation }),
      { initialProps: { generation: 1 } },
    );
    try {
      act(() => { void result.current.run(() => old.promise, { onError }); });
      rerender({ generation: 2 });
      act(() => { void result.current.run(() => current.promise, { onError }); });
      await act(async () => { old.reject(new Error("late")); await old.promise.catch(() => undefined); });
      expect(onError).not.toHaveBeenCalled();
      expect(result.current.pending).toBe(true);
      await act(async () => { current.resolve(); await current.promise; });
      expect(result.current.pending).toBe(false);
      expect(unhandled.count).toBe(0);
    } finally {
      unmount();
      unhandled.dispose();
    }
  });

  it("新 generation 复用旧 request Promise 时不取得结算权，settle 后可接新请求", async () => {
    const old = deferred<string>();
    const retry = deferred<string>();
    const effects = vi.fn();
    const starts = vi.fn();
    const { result, rerender } = renderHook(
      ({ generation }) => useOwnedAsyncAction({ scope: "profile:7", generation }),
      { initialProps: { generation: 1 } },
    );
    act(() => { void result.current.run(() => old.promise, { onStart: starts, onSuccess: effects }); });
    rerender({ generation: 2 });
    act(() => { void result.current.run(() => old.promise, { onStart: starts, onSuccess: effects }); });
    expect(starts).toHaveBeenCalledTimes(1);
    expect(result.current.pending).toBe(false);
    await act(async () => { old.resolve("old"); await old.promise; });
    expect(effects).not.toHaveBeenCalled();
    act(() => { void result.current.run(() => retry.promise, { onStart: starts, onSuccess: effects }); });
    expect(starts).toHaveBeenCalledTimes(2);
    expect(result.current.pending).toBe(true);
    await act(async () => { retry.resolve("new"); await retry.promise; });
    expect(effects).toHaveBeenCalledWith("new");
    expect(result.current.pending).toBe(false);
  });
});
