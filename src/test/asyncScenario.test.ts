import { afterEach, describe, expect, it, vi } from "vitest";
import { createRequestLedger, deferred, observeUnhandledRejections } from "./asyncScenario";

describe("asyncScenario", () => {
  afterEach(() => vi.restoreAllMocks());

  it("deferred 原样 resolve/reject，二次 settle 无效且多个 gate 独立", async () => {
    const first = deferred<string>();
    const second = deferred<string>();
    const original = first.promise;
    const failure = new Error("gate failed");

    first.resolve("winner");
    first.reject(failure);
    first.resolve("late");
    second.reject(failure);

    expect(first.promise).toBe(original);
    await expect(first.promise).resolves.toBe("winner");
    await expect(second.promise).rejects.toBe(failure);
  });

  it("ledger 保留 method、URL query、严格顺序与重复次数，不复制敏感运输字段", () => {
    const ledger = createRequestLedger();
    const secret = "ledger-secret-marker";
    ledger.record("/api/items?page=2", {
      method: "post",
      body: secret,
      headers: { Authorization: secret, Cookie: secret },
      credentials: "include",
    });
    ledger.record("/api/items?page=2", { method: "POST" });
    ledger.record(new Request("https://example.test/api/items?id=7", { method: "DELETE" }));

    expect(ledger.entries).toEqual([
      { order: 1, method: "POST", url: "/api/items?page=2" },
      { order: 2, method: "POST", url: "/api/items?page=2" },
      { order: 3, method: "DELETE", url: "https://example.test/api/items?id=7" },
    ]);
    expect(ledger.entries.filter(({ method }) => method === "POST")).toHaveLength(2);
    expect(JSON.stringify(ledger.entries)).not.toContain(secret);
  });

  it("未处理拒绝探针只安全计数，dispose 精确清理且不吞 Promise rejection", async () => {
    const add = vi.spyOn(window, "addEventListener");
    const remove = vi.spyOn(window, "removeEventListener");
    const observer = observeUnhandledRejections();
    const failure = new Error("handled failure");

    try {
      await expect(Promise.reject(failure)).rejects.toBe(failure);
      expect(observer.count).toBe(0);
      const event = new Event("unhandledrejection", { cancelable: true });
      expect(window.dispatchEvent(event)).toBe(true);
      expect(event.defaultPrevented).toBe(false);
      expect(observer.count).toBe(1);
    } finally {
      observer.dispose();
    }
    observer.dispose();
    window.dispatchEvent(new Event("unhandledrejection"));
    expect(observer.count).toBe(1);
    const listener = add.mock.calls.find(([type]) => type === "unhandledrejection")?.[1];
    expect(remove.mock.calls.filter(([type]) => type === "unhandledrejection")).toEqual([
      ["unhandledrejection", listener],
    ]);
  });
});
