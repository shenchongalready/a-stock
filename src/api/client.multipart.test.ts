import { afterEach, describe, expect, it, vi } from "vitest";
import { api, TimeoutError } from "./client";
import { resetAuthCoordinatorForTests } from "./authCoordinator";

afterEach(() => {
  vi.useRealTimers();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  document.cookie = "a_stock_csrf=; Max-Age=0; path=/";
  resetAuthCoordinatorForTests();
});

describe("api client · multipart transport", () => {
  it("原样传 FormData，浏览器接管 boundary，并保留 cookie/CSRF/清理", async () => {
    vi.useFakeTimers();
    document.cookie = "a_stock_csrf=csrf-multipart; path=/";
    const external = new AbortController();
    const add = vi.spyOn(external.signal, "addEventListener");
    const remove = vi.spyOn(external.signal, "removeEventListener");
    const stringify = vi.spyOn(JSON, "stringify");
    const fetchMock = vi.fn(async () => new Response('{"success":true,"data":{"task":{"id":9}}}', {
      status: 200,
      headers: { "Content-Type": "application/json" },
    }));
    vi.stubGlobal("fetch", fetchMock);
    const file = new File(["raw"], "journal.csv", { type: "text/csv" });
    const form = new FormData();
    form.append("file", file);
    form.append("account_id", "7");
    form.append("persist_reviews", "true");

    await expect(api.post("/trade-journal/analyze", form, undefined, {
      signal: external.signal,
      timeoutMs: 120_000,
    })).resolves.toEqual({ task: { id: 9 } });

    const [, init] = fetchMock.mock.calls[0] as unknown as [string, RequestInit];
    expect(init).toMatchObject({ method: "POST", credentials: "include", body: form });
    expect(init.headers).toMatchObject({ Accept: "application/json", "X-CSRF-Token": "csrf-multipart" });
    expect(Object.keys(init.headers as Record<string, string>)).not.toContain("Content-Type");
    expect(stringify).not.toHaveBeenCalled();
    expect(add).toHaveBeenCalledWith("abort", expect.any(Function), { once: true });
    expect(remove).toHaveBeenCalledWith("abort", expect.any(Function));
    expect(vi.getTimerCount()).toBe(0);
  });

  it("multipart 超时会 abort fetch 并精确清理外部 listener/timer", async () => {
    vi.useFakeTimers();
    const external = new AbortController();
    const remove = vi.spyOn(external.signal, "removeEventListener");
    let requestSignal: AbortSignal | undefined;
    vi.stubGlobal("fetch", vi.fn((_input: RequestInfo | URL, init?: RequestInit) => {
      requestSignal = init?.signal as AbortSignal;
      return new Promise<Response>((_resolve, reject) => {
        requestSignal?.addEventListener("abort", () => reject(requestSignal?.reason), { once: true });
      });
    }));

    const pending = api.post("/trade-journal/analyze", new FormData(), undefined, {
      signal: external.signal,
      timeoutMs: 17,
    });
    const rejected = expect(pending).rejects.toBeInstanceOf(TimeoutError);
    await vi.advanceTimersByTimeAsync(17);
    await rejected;

    expect(requestSignal?.aborted).toBe(true);
    expect(remove).toHaveBeenCalledWith("abort", expect.any(Function));
    expect(vi.getTimerCount()).toBe(0);
  });
});
