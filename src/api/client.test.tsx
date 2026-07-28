import type { ReactNode } from "react";
import { QueryClient, QueryClientProvider, useQuery } from "@tanstack/react-query";
import { act, render, renderHook, waitFor } from "@testing-library/react";
import { delay, http, HttpResponse } from "msw";
import { setupServer } from "msw/node";
import { afterAll, afterEach, beforeAll, describe, expect, it, vi } from "vitest";
import { api, ApiError, DEFAULT_TIMEOUT_MS, LONG_TIMEOUT_MS, TimeoutError } from "./client";
import { AuthProvider, useAuth } from "@/app/auth";
import { AUTH_ME_KEY, useLogin, useLogout } from "./hooks/auth";
import { createLoginSubmission, getAuthGeneration, resetAuthCoordinatorForTests } from "./authCoordinator";

const server = setupServer(
  http.get("*/api/__test__/slow-timeout", async () => {
    await delay(250);
    return HttpResponse.json({ ok: true });
  }),
);

function makeQueryClient() {
  return new QueryClient({ defaultOptions: { queries: { retry: false } } });
}

function makeWrapper(queryClient: QueryClient) {
  return function Wrapper({ children }: { children: ReactNode }) {
    return <QueryClientProvider client={queryClient}>{children}</QueryClientProvider>;
  };
}

beforeAll(() => server.listen({ onUnhandledRequest: "error" }));

afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
  server.resetHandlers();
  document.cookie = "a_stock_csrf=; Max-Age=0; path=/";
  resetAuthCoordinatorForTests();
});

afterAll(() => server.close());

describe("api client · MSW 慢响应与 React Query 取消", () => {
  it("慢响应超过 timeoutMs 后以 TimeoutError 进入 query 错误态", async () => {
    const queryClient = makeQueryClient();
    const { result } = renderHook(
      () =>
        useQuery({
          queryKey: ["client", "slow-timeout"],
          queryFn: ({ signal }) => api.get("/__test__/slow-timeout", undefined, { signal, timeoutMs: 20 }),
        }),
      { wrapper: makeWrapper(queryClient) },
    );

    await waitFor(() => expect(result.current.isError).toBe(true));
    expect(result.current.error).toBeInstanceOf(TimeoutError);
    expect(result.current.error).toMatchObject({ message: "请求超时", timeoutMs: 20 });
    queryClient.clear();
  });

  it("卸载 query 会 abort inflight fetch，取消不落 query error", async () => {
    let requestSignal: AbortSignal | undefined;
    server.use(
      http.get("*/api/__test__/cancel", async ({ request }) => {
        requestSignal = request.signal;
        await delay(250);
        return HttpResponse.json({ ok: true });
      }),
    );
    const queryClient = makeQueryClient();
    const queryKey = ["client", "cancel"] as const;
    const { unmount } = renderHook(
      () =>
        useQuery({
          queryKey,
          queryFn: ({ signal }) => api.get("/__test__/cancel", undefined, { signal }),
        }),
      { wrapper: makeWrapper(queryClient) },
    );

    await waitFor(() => expect(requestSignal).toBeDefined());
    unmount();
    await waitFor(() => expect(requestSignal?.aborted).toBe(true));
    expect(queryClient.getQueryState(queryKey)?.error).toBeNull();
    expect(queryClient.getQueryState(queryKey)?.status).toBe("pending");
    queryClient.clear();
  });
});

describe("api client · timeout/signal/传输不变量", () => {
  it("导出普通与长请求超时分档", () => {
    expect(DEFAULT_TIMEOUT_MS).toBe(20_000);
    expect(LONG_TIMEOUT_MS).toBe(60_000);
  });

  it("超时主动 abort fetch，并抛可识别 TimeoutError", async () => {
    vi.useFakeTimers();
    let fetchSignal: AbortSignal | undefined;
    vi.stubGlobal(
      "fetch",
      vi.fn((_input: RequestInfo | URL, init?: RequestInit) => {
        const signal = init?.signal;
        if (!(signal instanceof AbortSignal)) throw new Error("fetch signal missing");
        fetchSignal = signal;
        return new Promise<Response>((_resolve, reject) => {
          signal.addEventListener("abort", () => reject(signal.reason), { once: true });
        });
      }),
    );

    const pending = api.get("/__test__/timeout", undefined, { timeoutMs: 15 });
    const rejected = expect(pending).rejects.toMatchObject({ name: "TimeoutError", message: "请求超时", timeoutMs: 15 });
    await vi.advanceTimersByTimeAsync(15);
    await rejected;
    expect(fetchSignal?.aborted).toBe(true);
    expect(vi.getTimerCount()).toBe(0);
  });

  it("外部 abort 传导到 fetch，保留 AbortError 而不伪装成超时", async () => {
    vi.useFakeTimers();
    let fetchSignal: AbortSignal | undefined;
    vi.stubGlobal(
      "fetch",
      vi.fn((_input: RequestInfo | URL, init?: RequestInit) => {
        const signal = init?.signal;
        if (!(signal instanceof AbortSignal)) throw new Error("fetch signal missing");
        fetchSignal = signal;
        return new Promise<Response>((_resolve, reject) => {
          signal.addEventListener("abort", () => reject(signal.reason), { once: true });
        });
      }),
    );
    const external = new AbortController();
    const pending = api.get("/__test__/external-abort", undefined, { signal: external.signal, timeoutMs: 10_000 });
    external.abort();

    await expect(pending).rejects.toMatchObject({ name: "AbortError" });
    expect(fetchSignal?.aborted).toBe(true);
    expect(vi.getTimerCount()).toBe(0);
  });

  it("方法 opts 透传且完成后清 timer；CSRF 与 success 信封仍生效", async () => {
    vi.useFakeTimers();
    document.cookie = "a_stock_csrf=csrf-test; path=/";
    const fetchMock = vi.fn(async () =>
      new Response(JSON.stringify({ success: true, data: { ok: true } }), {
        status: 200,
        headers: { "Content-Type": "application/json" },
      }),
    );
    vi.stubGlobal("fetch", fetchMock);
    const external = new AbortController();

    await expect(api.post("/__test__/envelope", { value: 7 }, { q: "x" }, { signal: external.signal, timeoutMs: 321 })).resolves.toEqual({ ok: true });
    const [url, init] = fetchMock.mock.calls[0] as unknown as [string, RequestInit];
    expect(url).toContain("/api/__test__/envelope?q=x");
    expect(init).toMatchObject({ method: "POST", credentials: "include", body: JSON.stringify({ value: 7 }) });
    expect(init.headers).toMatchObject({ "Content-Type": "application/json", "X-CSRF-Token": "csrf-test" });
    expect(init.signal).toBeInstanceOf(AbortSignal);
    expect(vi.getTimerCount()).toBe(0);
  });

  it("受保护 401 携不可变 generation/安全类别派发 unauthorized；204 不变量保留", async () => {
    const unauthorized = vi.fn();
    window.addEventListener("api:unauthorized", unauthorized);
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(
        new Response(JSON.stringify({ detail: "login required" }), {
          status: 401,
          headers: { "Content-Type": "application/json" },
        }),
      )
      .mockResolvedValueOnce(new Response(null, { status: 204 }));
    vi.stubGlobal("fetch", fetchMock);

    const rejected = await api.get("/__test__/unauthorized").catch((error: unknown) => error);
    expect(rejected).toBeInstanceOf(ApiError);
    expect(rejected).toMatchObject({ status: 401, detail: "login required" });
    expect(unauthorized).toHaveBeenCalledTimes(1);
    expect((unauthorized.mock.calls[0]?.[0] as CustomEvent).detail).toEqual({
      generation: getAuthGeneration(),
      category: "protected",
    });
    await expect(api.del("/__test__/empty")).resolves.toBeUndefined();
    window.removeEventListener("api:unauthorized", unauthorized);
  });

  it.each([401, 403])("/auth/login %i 仅归一凭据错误，不派 session unauthorized", async (status) => {
    const unauthorized = vi.fn();
    window.addEventListener("api:unauthorized", unauthorized);
    vi.stubGlobal("fetch", vi.fn(async () => new Response(JSON.stringify({ detail: "bad credential" }), {
      status,
      headers: { "Content-Type": "application/json" },
    })));

    await expect(api.post("/auth/login", { username_or_email: "bad", password: "bad" })).rejects.toMatchObject({ status });
    expect(unauthorized).not.toHaveBeenCalled();
    window.removeEventListener("api:unauthorized", unauthorized);
  });
});

describe("F-P1-05 · 跨用户缓存隔离", () => {
  const userA = { id: 1, username: "user-a", display_name: "A", email: null, role: "user", status: "active" };
  const userB = { id: 2, username: "user-b", display_name: "B", email: null, role: "user", status: "active" };

  function seedUserACache(queryClient: QueryClient) {
    queryClient.setQueryData(AUTH_ME_KEY, userA);
    queryClient.setQueryData(["portfolio", "positions"], [{ ts_code: "600519.SH", owner: "A" }]);
    queryClient.setQueryData(["decision-journal"], { owner: "A", cards: [7] });
  }

  function AuthStateProbe() {
    const auth = useAuth();
    return <span>{auth.status}:{auth.user?.username ?? "none"}</span>;
  }

  function makeAuthWrapper(queryClient: QueryClient) {
    return function AuthWrapper({ children }: { children: ReactNode }) {
      return (
        <QueryClientProvider client={queryClient}>
          <AuthProvider>{children}</AuthProvider>
        </QueryClientProvider>
      );
    };
  }

  it("A 会话被 401 踢下线：client 事件触发全缓存清理，仅保留显式 guest 态", async () => {
    const queryClient = makeQueryClient();
    seedUserACache(queryClient);
    vi.stubGlobal("fetch", vi.fn(async () =>
      new Response(JSON.stringify({ detail: "session expired" }), {
        status: 401,
        headers: { "Content-Type": "application/json" },
      }),
    ));
    const view = render(
      <QueryClientProvider client={queryClient}>
        <AuthProvider><AuthStateProbe /></AuthProvider>
      </QueryClientProvider>,
    );

    await act(async () => {
      await expect(api.get("/__test__/expired-session")).rejects.toMatchObject({ status: 401 });
    });
    expect(queryClient.getQueryData(["portfolio", "positions"])).toBeUndefined();
    expect(queryClient.getQueryData(["decision-journal"])).toBeUndefined();
    expect(queryClient.getQueryData(AUTH_ME_KEY)).toBeNull();
    expect(queryClient.getQueryCache().getAll().map((query) => query.queryKey)).toEqual([AUTH_ME_KEY]);
    await waitFor(() => expect(view.getByText("guest:none")).toBeInTheDocument());
    view.unmount();
    queryClient.clear();
  });

  it("A 未触发 401 直接登录 B：登录成功先清 A 残留，再写 B 且保留调用方 onSuccess", async () => {
    const queryClient = makeQueryClient();
    seedUserACache(queryClient);
    vi.stubGlobal("fetch", vi.fn(async () =>
      new Response(JSON.stringify({ user: userB, session: { id: "session-b" } }), {
        status: 200,
        headers: { "Content-Type": "application/json" },
      }),
    ));
    const { result } = renderHook(() => ({ login: useLogin(), auth: useAuth() }), { wrapper: makeAuthWrapper(queryClient) });
    const callerOnSuccess = vi.fn();

    act(() => result.current.login.mutate(
      createLoginSubmission("user-b", "secret"),
      { onSuccess: callerOnSuccess },
    ));
    await waitFor(() => expect(callerOnSuccess).toHaveBeenCalledTimes(1));
    expect(queryClient.getQueryData(["portfolio", "positions"])).toBeUndefined();
    expect(queryClient.getQueryData(["decision-journal"])).toBeUndefined();
    expect(queryClient.getQueryData(AUTH_ME_KEY)).toEqual(userB);
    expect(queryClient.getQueryCache().getAll().map((query) => query.queryKey)).toEqual([AUTH_ME_KEY]);
    await waitFor(() => expect(result.current.auth).toMatchObject({ status: "authed", user: userB }));
    queryClient.clear();
  });

  it("主动 logout 同样先清私有缓存、再稳定写 guest", async () => {
    const queryClient = makeQueryClient();
    seedUserACache(queryClient);
    vi.stubGlobal("fetch", vi.fn(async () => new Response("{}", { status: 200, headers: { "Content-Type": "application/json" } })));
    const { result } = renderHook(() => ({ logout: useLogout(), auth: useAuth() }), { wrapper: makeAuthWrapper(queryClient) });

    act(() => result.current.logout.mutate());
    await waitFor(() => expect(result.current.auth.status).toBe("guest"));
    expect(queryClient.getQueryData(["portfolio", "positions"])).toBeUndefined();
    expect(queryClient.getQueryData(AUTH_ME_KEY)).toBeNull();
    queryClient.clear();
  });
});
