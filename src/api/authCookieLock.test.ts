import { describe, expect, it, vi } from "vitest";
import { AuthCookieLockUnavailableError, createAuthCookieLock } from "./authCookieLock";

function deferred<T>() {
  let resolve!: (value: T) => void;
  let reject!: (reason?: unknown) => void;
  const promise = new Promise<T>((res, rej) => { resolve = res; reject = rej; });
  return { promise, resolve, reject };
}

class SharedLockManager {
  private tail: Promise<void> = Promise.resolve();
  active = 0;
  maxActive = 0;
  readonly requests: Array<{ name: string; signal: AbortSignal }> = [];

  request<T>(
    name: string,
    options: { mode: "exclusive"; signal: AbortSignal },
    callback: () => Promise<T>,
  ): Promise<T> {
    this.requests.push({ name, signal: options.signal });
    const result = this.tail.then(async () => {
      if (options.signal.aborted) throw options.signal.reason;
      this.active += 1;
      this.maxActive = Math.max(this.maxActive, this.active);
      try {
        return await callback();
      } finally {
        this.active -= 1;
      }
    });
    this.tail = result.then(() => undefined, () => undefined);
    return result;
  }
}

describe("auth cookie cross-tab lock", () => {
  it.each([
    ["logout A→login B", "logout", "login"],
    ["login A→login B", "login-a", "login-b"],
  ])("两个独立标签 %s 严格串行且最终执行后发 B", async (_label, firstName, secondName) => {
    const manager = new SharedLockManager();
    const tabA = createAuthCookieLock({ locks: manager });
    const tabB = createAuthCookieLock({ locks: manager });
    const firstGate = deferred<void>();
    const order: string[] = [];

    const first = tabA.run("random-a", async () => {
      order.push(`${firstName}:start`);
      await firstGate.promise;
      order.push(`${firstName}:end`);
      return firstName;
    });
    const second = tabB.run("random-b", async () => {
      order.push(`${secondName}:start`);
      return secondName;
    });

    await Promise.resolve();
    expect(order).toEqual([`${firstName}:start`]);
    firstGate.resolve();
    await expect(Promise.all([first, second])).resolves.toEqual([firstName, secondName]);
    expect(order).toEqual([`${firstName}:start`, `${firstName}:end`, `${secondName}:start`]);
    expect(manager.maxActive).toBe(1);
    expect(JSON.stringify(manager.requests)).not.toMatch(/login-a|login-b|logout|password|username/i);
  });

  it("首个标签失败后释放锁，第二个标签仍执行", async () => {
    const manager = new SharedLockManager();
    const tabA = createAuthCookieLock({ locks: manager });
    const tabB = createAuthCookieLock({ locks: manager });
    const second = vi.fn(async () => "B");
    const firstResult = tabA.run("random-a", async () => { throw new Error("A failed"); });
    const secondResult = tabB.run("random-b", second);
    await expect(firstResult).rejects.toThrow("A failed");
    await expect(secondResult).resolves.toBe("B");
    expect(second).toHaveBeenCalledTimes(1);
    expect(manager.maxActive).toBe(1);
  });

  it("卸载中止排队锁；缺少 Web Locks 时生产回退明确 fail-closed", async () => {
    const manager = new SharedLockManager();
    const tabA = createAuthCookieLock({ locks: manager });
    const tabB = createAuthCookieLock({ locks: manager });
    const gate = deferred<void>();
    const first = tabA.run("random-a", () => gate.promise);
    const secondAction = vi.fn(async () => "B");
    const second = tabB.run("random-b", secondAction);
    await Promise.resolve();
    tabB.dispose();
    gate.resolve();
    await expect(first).resolves.toBeUndefined();
    await expect(second).rejects.toMatchObject({ name: "AbortError" });
    expect(secondAction).not.toHaveBeenCalled();

    const unavailable = createAuthCookieLock({ locks: null });
    const failure = unavailable.run("random", async () => "never");
    await expect(failure).rejects.toBeInstanceOf(AuthCookieLockUnavailableError);
    await expect(failure).rejects.toThrow("升级或改用支持 Web Locks 的浏览器");
    await expect(failure).rejects.not.toThrow("关闭其他标签页");
  });
});
