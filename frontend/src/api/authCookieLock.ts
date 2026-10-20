const AUTH_COOKIE_LOCK = "a-stock-auth-cookie-write";
const LOCK_WAIT_TIMEOUT_MS = 60_000;

interface LockManagerLike {
  request<T>(
    name: string,
    options: { mode: "exclusive"; signal: AbortSignal },
    callback: () => Promise<T>,
  ): Promise<T>;
}

export interface AuthCookieLockOptions {
  locks?: LockManagerLike | null;
  timeoutMs?: number;
  /** Vitest/jsdom 没有 Web Locks；仅测试可退回同进程串行。 */
  allowProcessFallback?: boolean;
}

export class AuthCookieLockUnavailableError extends Error {
  constructor() {
    super("浏览器不支持安全的跨标签登录，请升级或改用支持 Web Locks 的浏览器后重试");
    this.name = "AuthCookieLockUnavailableError";
  }
}

let testProcessTail: Promise<void> = Promise.resolve();

function processSerial<T>(execute: () => Promise<T>): Promise<T> {
  const result = testProcessTail.then(execute);
  testProcessTail = result.then(() => undefined, () => undefined);
  return result;
}

export function createAuthCookieLock(options: AuthCookieLockOptions = {}) {
  const detected = typeof navigator === "undefined"
    ? null
    : (navigator as Navigator & { locks?: LockManagerLike }).locks ?? null;
  const locks = options.locks === undefined ? detected : options.locks;
  const timeoutMs = options.timeoutMs ?? LOCK_WAIT_TIMEOUT_MS;
  const waiting = new Set<AbortController>();

  return {
    run<T>(_intentId: string, execute: () => Promise<T>): Promise<T> {
      if (!locks) {
        if (options.allowProcessFallback) return processSerial(execute);
        return Promise.reject(new AuthCookieLockUnavailableError());
      }
      const controller = new AbortController();
      waiting.add(controller);
      const timer = setTimeout(() => controller.abort(new DOMException("认证写锁等待超时", "TimeoutError")), timeoutMs);
      return locks.request(AUTH_COOKIE_LOCK, { mode: "exclusive", signal: controller.signal }, execute)
        .finally(() => {
          clearTimeout(timer);
          waiting.delete(controller);
        });
    },
    dispose() {
      waiting.forEach((controller) => controller.abort(new DOMException("页面已关闭", "AbortError")));
      waiting.clear();
    },
  };
}

const defaultAuthCookieLock = createAuthCookieLock({
  allowProcessFallback: import.meta.env.MODE === "test",
});

export function runWithAuthCookieLock<T>(intentId: string, execute: () => Promise<T>): Promise<T> {
  return defaultAuthCookieLock.run(intentId, execute);
}

export function disposeAuthCookieLock(): void {
  defaultAuthCookieLock.dispose();
}
