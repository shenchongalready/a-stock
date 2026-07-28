import { act, renderHook } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { deferred, observeUnhandledRejections } from "@/test/asyncScenario";
import { useSingleFlight } from "./useSingleFlight";

describe("useSingleFlight", () => {
  afterEach(() => vi.restoreAllMocks());

  it("同 key 只执行首个 factory，并返回同一个原始 Promise", async () => {
    const pending = deferred<string>();
    const firstFactory = vi.fn(() => pending.promise);
    const followerFactory = vi.fn(() => Promise.resolve("follower"));
    const { result } = renderHook(() => useSingleFlight());

    const first = result.current.run("same", firstFactory);
    const follower = result.current.run("same", followerFactory);
    expect(first).toBe(pending.promise);
    expect(follower).toBe(first);
    expect(firstFactory).toHaveBeenCalledTimes(1);
    expect(followerFactory).not.toHaveBeenCalled();

    pending.resolve("winner");
    await expect(first).resolves.toBe("winner");
    const retry = result.current.run("same", () => Promise.resolve("retry"));
    expect(retry).not.toBe(first);
    await expect(retry).resolves.toBe("retry");
  });

  it("异 key 真并行，分别按自己的 settle 释放", async () => {
    const a = deferred<string>();
    const b = deferred<string>();
    const { result } = renderHook(() => useSingleFlight());

    const first = result.current.run("a", () => a.promise);
    const second = result.current.run("b", () => b.promise);
    expect(first).toBe(a.promise);
    expect(second).toBe(b.promise);
    expect(second).not.toBe(first);

    b.resolve("b");
    await expect(second).resolves.toBe("b");
    expect(result.current.run("a", () => Promise.resolve("wrong"))).toBe(first);
    a.resolve("a");
    await expect(first).resolves.toBe("a");
  });

  it("reject 原样透出、精确释放，且不产生 secondary unhandled rejection", async () => {
    const pending = deferred<string>();
    const unhandled = observeUnhandledRejections();
    const { result } = renderHook(() => useSingleFlight());
    const failure = new Error("first failed");
    try {
      const first = result.current.run("retry", () => pending.promise);
      const assertion = expect(first).rejects.toBe(failure);

      pending.reject(failure);
      await assertion;
      await Promise.resolve();
      expect(unhandled.count).toBe(0);
      await expect(result.current.run("retry", () => Promise.resolve("ok"))).resolves.toBe("ok");
    } finally {
      unhandled.dispose();
    }
  });

  it("卸载不取消或重放在途写", async () => {
    const pending = deferred<void>();
    const write = vi.fn();
    const factory = vi.fn(() => pending.promise.then(write));
    const { result, unmount } = renderHook(() => useSingleFlight());
    const request = result.current.run("write", factory);

    unmount();
    await act(async () => pending.resolve());
    await request;
    expect(factory).toHaveBeenCalledTimes(1);
    expect(write).toHaveBeenCalledTimes(1);
  });
});
