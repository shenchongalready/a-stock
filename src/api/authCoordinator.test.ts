import { afterEach, describe, expect, it } from "vitest";
import {
  createLoginSubmission,
  destroyLoginSecret,
  enqueueAuthIntent,
  isLatestAuthIntent,
  loginSecretCountForTests,
  readLoginSecret,
  resetAuthCoordinatorForTests,
} from "./authCoordinator";

function deferred<T>() {
  let resolve!: (value: T) => void;
  let reject!: (reason?: unknown) => void;
  const promise = new Promise<T>((res, rej) => {
    resolve = res;
    reject = rej;
  });
  return { promise, resolve, reject };
}

afterEach(() => resetAuthCoordinatorForTests());

describe("auth intent arbiter", () => {
  it("同 scope 同 tick 共享 Promise，只读取一份 secret、只执行一次", async () => {
    const gate = deferred<string>();
    const submission = createLoginSubmission("same-user", ["same", "secret"].join("-"));
    let executions = 0;
    const execute = async () => {
      executions += 1;
      expect(readLoginSecret(submission.secretId)).toBe(["same", "secret"].join("-"));
      return gate.promise;
    };

    const first = enqueueAuthIntent("login", submission.secretId, execute);
    const second = enqueueAuthIntent("login", submission.secretId, execute);
    expect(first).toBe(second);
    expect(executions).toBe(0);
    await Promise.resolve();
    expect(executions).toBe(1);

    gate.resolve("ok");
    const [a, b] = await Promise.all([first, second]);
    expect(a).toEqual(b);
    expect(isLatestAuthIntent(a.intentId)).toBe(true);
    destroyLoginSecret(submission.secretId);
    expect(loginSecretCountForTests()).toBe(0);
  });

  it("不同 intent 的 Cookie 写严格串行，失败 settle 后同 scope 可人工重试", async () => {
    const firstGate = deferred<string>();
    const order: string[] = [];
    const first = enqueueAuthIntent("logout", "session", async () => {
      order.push("first:start");
      await firstGate.promise;
      order.push("first:end");
      throw new Error("failed");
    });
    const second = enqueueAuthIntent("login", "next", async () => {
      order.push("second:start");
      return "next";
    });

    await Promise.resolve();
    expect(order).toEqual(["first:start"]);
    firstGate.resolve("done");
    await expect(first).rejects.toThrow("failed");
    await expect(second).resolves.toMatchObject({ value: "next" });
    expect(order).toEqual(["first:start", "first:end", "second:start"]);

    await expect(enqueueAuthIntent("logout", "session", async () => "retry")).resolves.toMatchObject({ value: "retry" });
  });
});
