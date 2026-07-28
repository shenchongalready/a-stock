import type { ReactNode } from "react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, render, renderHook, screen, waitFor } from "@testing-library/react";
import { MemoryRouter, useLocation } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";

const toastMocks = vi.hoisted(() => ({ success: vi.fn(), error: vi.fn() }));
vi.mock("sonner", () => ({ toast: toastMocks }));

import { api } from "@/api/client";
import {
  advanceAuthGeneration,
  AuthWriteFrozenError,
  createLoginSubmission,
  getAuthGeneration,
  resetAuthCoordinatorForTests,
} from "@/api/authCoordinator";
import { AUTH_ME_KEY, useLogin, useLogout } from "@/api/hooks/auth";
import { AuthProvider, useAuth } from "./auth";
import { AUTH_EPOCH_STORAGE_KEY } from "./authEpoch";
import { assertNoSensitiveState } from "@/test/sensitiveStateAudit";

const userA = { id: 1, username: "admin-a", display_name: "A", email: null, role: "ADMIN", status: "active" };
const userB = { id: 2, username: "user-b", display_name: "B", email: null, role: "USER", status: "active" };

function deferred<T>() {
  let resolve!: (value: T) => void;
  const promise = new Promise<T>((res) => { resolve = res; });
  return { promise, resolve };
}

function queryClient() {
  return new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } });
}

function wrapper(client: QueryClient) {
  return function Wrapper({ children }: { children: ReactNode }) {
    return <QueryClientProvider client={client}>{children}</QueryClientProvider>;
  };
}

function AuthProbe() {
  const auth = useAuth();
  const location = useLocation();
  const ops = (auth.role ?? "").toLowerCase() === "admin" ? "ops-visible" : "ops-hidden";
  return <div>{auth.status}|{auth.user?.username ?? "none"}|{ops}|{location.pathname}{location.search}</div>;
}

function renderAuth(client: QueryClient, path = "/ops?tab=audit") {
  return render(
    <QueryClientProvider client={client}>
      <AuthProvider>
        <MemoryRouter initialEntries={[path]}><AuthProbe /></MemoryRouter>
      </AuthProvider>
    </QueryClientProvider>,
  );
}

function assertAuthStateClean(queryClient: QueryClient, secrets: string[], consoleCalls: unknown[] = []) {
  assertNoSensitiveState({
    sensitive: secrets.map((value, index) => ({ id: `login-secret-${index + 1}`, value })),
    queryClient,
    extras: {
      toastSuccess: toastMocks.success.mock.calls,
      toastError: toastMocks.error.mock.calls,
      consoleError: consoleCalls,
    },
  });
}

afterEach(() => {
  toastMocks.success.mockClear();
  toastMocks.error.mockClear();
  vi.restoreAllMocks();
  resetAuthCoordinatorForTests();
  vi.unstubAllGlobals();
});

describe("auth generation 与 Cookie intent", () => {
  it("旧 A 请求迟到 401 时不清 B cache/user/role/URL", async () => {
    vi.stubGlobal("BroadcastChannel", undefined);
    const client = queryClient();
    client.setQueryData(AUTH_ME_KEY, userA);
    client.setQueryData(["private", "owner"], "A");
    const oldResponse = deferred<Response>();
    vi.stubGlobal("fetch", vi.fn(() => oldResponse.promise));
    renderAuth(client, "/portfolio?account=202&mode=live");

    const oldRequest = api.get("/__test__/old-a-write");
    await act(async () => {
      advanceAuthGeneration();
      client.clear();
      client.setQueryData(AUTH_ME_KEY, userB);
      client.setQueryData(["private", "owner"], "B");
    });
    oldResponse.resolve(new Response(JSON.stringify({ detail: "expired A" }), { status: 401 }));
    await expect(oldRequest).rejects.toMatchObject({ status: 401 });

    expect(client.getQueryData(AUTH_ME_KEY)).toEqual(userB);
    expect(client.getQueryData(["private", "owner"])).toBe("B");
    expect(screen.getByText("authed|user-b|ops-hidden|/portfolio?account=202&mode=live")).toBeInTheDocument();
  });

  it("A/B login 严格串行，只有最后意图 B 提交 cache/toast", async () => {
    const consoleError = vi.spyOn(console, "error").mockImplementation(() => undefined);
    const client = queryClient();
    const responses: Array<{ body: Record<string, string>; resolve: (response: Response) => void }> = [];
    let active = 0;
    let maxActive = 0;
    let cookieUser = userA;
    const fetchMock = vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (url.includes("/auth/me")) return Promise.resolve(new Response(JSON.stringify(cookieUser), { status: 200 }));
      const body = JSON.parse(String(init?.body)) as Record<string, string>;
      active += 1;
      maxActive = Math.max(maxActive, active);
      return new Promise<Response>((resolve) => responses.push({
        body,
        resolve: (response) => {
          active -= 1;
          cookieUser = body.username_or_email === "user-b" ? userB : userA;
          resolve(response);
        },
      }));
    });
    vi.stubGlobal("fetch", fetchMock);
    const { result } = renderHook(() => ({ first: useLogin(), second: useLogin() }), { wrapper: wrapper(client) });
    const secretA = ["alpha", "credential"].join("-");
    const secretB = ["beta", "credential"].join("-");

    act(() => {
      result.current.first.mutate(createLoginSubmission("admin-a", secretA));
      result.current.second.mutate(createLoginSubmission("user-b", secretB));
    });
    await waitFor(() => expect(responses).toHaveLength(1));
    expect(responses[0]?.body).toEqual({ username_or_email: "admin-a", password: secretA });
    responses[0]?.resolve(new Response(JSON.stringify({ user: userA }), { status: 200 }));
    await waitFor(() => expect(responses).toHaveLength(2));
    expect(client.getQueryData(AUTH_ME_KEY)).toBeUndefined();
    expect(responses[1]?.body).toEqual({ username_or_email: "user-b", password: secretB });
    responses[1]?.resolve(new Response(JSON.stringify({ user: userB }), { status: 200 }));

    await waitFor(() => expect(client.getQueryData(AUTH_ME_KEY)).toEqual(userB));
    expect(maxActive).toBe(1);
    expect(toastMocks.success).toHaveBeenCalledTimes(1);
    await expect(api.get("/auth/me")).resolves.toEqual(userB);
    assertAuthStateClean(client, [secretA, secretB], consoleError.mock.calls);
  });

  it.each([401, 403])("登录凭据 %i settle 后密码零驻留且仍只以 opaque id 入 mutation", async (status) => {
    const consoleError = vi.spyOn(console, "error").mockImplementation(() => undefined);
    const client = queryClient();
    const password = ["rejected", status.toString(), "credential"].join("-");
    const fetchMock = vi.fn(async (_input: RequestInfo | URL, _init?: RequestInit) =>
      new Response(JSON.stringify({ detail: "credentials rejected" }), { status }));
    vi.stubGlobal("fetch", fetchMock);
    const { result } = renderHook(() => useLogin(), { wrapper: wrapper(client) });
    const submission = createLoginSubmission("rejected-user", password);

    let request!: ReturnType<typeof result.current.mutateAsync>;
    act(() => { request = result.current.mutateAsync(submission); });
    await expect(request).rejects.toThrow(`HTTP ${status}`);
    await waitFor(() => expect(toastMocks.error).toHaveBeenCalledWith("登录失败:用户名或密码错误"));
    expect(fetchMock).toHaveBeenCalledTimes(1);
    expect(JSON.parse(String(fetchMock.mock.calls[0]?.[1]?.body))).toEqual({
      username_or_email: "rejected-user",
      password,
    });
    expect(client.getMutationCache().getAll().map((mutation) => mutation.state.variables)).toEqual([
      expect.objectContaining({ username_or_email: "rejected-user", secretId: submission.secretId }),
    ]);
    assertAuthStateClean(client, [password], consoleError.mock.calls);
  });

  it("旧 logout 后明确 login B：Cookie 写串行且旧 logout 不落 guest", async () => {
    const client = queryClient();
    client.setQueryData(AUTH_ME_KEY, userA);
    const calls: Array<{ url: string; resolve: (response: Response) => void }> = [];
    let active = 0;
    let maxActive = 0;
    vi.stubGlobal("fetch", vi.fn((input: RequestInfo | URL) => {
      active += 1;
      maxActive = Math.max(maxActive, active);
      return new Promise<Response>((resolve) => calls.push({
        url: String(input),
        resolve: (response) => { active -= 1; resolve(response); },
      }));
    }));
    const { result } = renderHook(() => ({ logout: useLogout(), login: useLogin() }), { wrapper: wrapper(client) });

    act(() => {
      result.current.logout.mutate();
      result.current.login.mutate(createLoginSubmission("user-b", ["next", "credential"].join("-")));
    });
    await waitFor(() => expect(calls).toHaveLength(1));
    expect(calls[0]?.url).toContain("/auth/logout");
    calls[0]?.resolve(new Response(JSON.stringify({ ok: true }), { status: 200 }));
    await waitFor(() => expect(calls).toHaveLength(2));
    expect(client.getQueryData(AUTH_ME_KEY)).toEqual(userA);
    expect(calls[1]?.url).toContain("/auth/login");
    calls[1]?.resolve(new Response(JSON.stringify({ user: userB }), { status: 200 }));
    await waitFor(() => expect(client.getQueryData(AUTH_ME_KEY)).toEqual(userB));
    expect(maxActive).toBe(1);
  });

  it("同 login scope 同 tick 只发一次 POST，两调用方共享结果", async () => {
    const client = queryClient();
    const gate = deferred<Response>();
    const fetchMock = vi.fn(() => gate.promise);
    vi.stubGlobal("fetch", fetchMock);
    const { result } = renderHook(() => ({ first: useLogin(), second: useLogin() }), { wrapper: wrapper(client) });
    const submission = createLoginSubmission("user-b", ["same", "credential"].join("-"));
    let first!: ReturnType<typeof result.current.first.mutateAsync>;
    let second!: ReturnType<typeof result.current.second.mutateAsync>;
    act(() => {
      first = result.current.first.mutateAsync(submission);
      second = result.current.second.mutateAsync(submission);
    });
    await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(1));
    gate.resolve(new Response(JSON.stringify({ user: userB }), { status: 200 }));
    const [a, b] = await Promise.all([first, second]);
    expect(a).toEqual(b);
    expect(client.getQueryData(AUTH_ME_KEY)).toEqual(userB);
    expect(toastMocks.success).toHaveBeenCalledTimes(1);
  });
});

describe("cross-tab epoch 与 focus reconciliation", () => {
  it("storage epoch 立即清 A/ADMIN、冻结写入口，并仅一次 /auth/me 收敛 B", async () => {
    vi.stubGlobal("BroadcastChannel", undefined);
    const client = queryClient();
    client.setQueryData(AUTH_ME_KEY, userA);
    client.setQueryData(["portfolio", "private"], { owner: "A" });
    const authResponse = deferred<Response>();
    const fetchMock = vi.fn((input: RequestInfo | URL) => {
      if (String(input).includes("/auth/me")) return authResponse.promise;
      return Promise.resolve(new Response("{}", { status: 200 }));
    });
    vi.stubGlobal("fetch", fetchMock);
    renderAuth(client);

    const message = JSON.stringify({ type: "auth-epoch", epoch: "remote-b-1" });
    act(() => {
      window.dispatchEvent(new StorageEvent("storage", { key: AUTH_EPOCH_STORAGE_KEY, newValue: message }));
      window.dispatchEvent(new StorageEvent("storage", { key: AUTH_EPOCH_STORAGE_KEY, newValue: message }));
    });
    expect(client.getQueryData(["portfolio", "private"])).toBeUndefined();
    expect(screen.getByText("loading|none|ops-hidden|/ops?tab=audit")).toBeInTheDocument();
    await expect(api.post("/themes", { name: "blocked" })).rejects.toBeInstanceOf(AuthWriteFrozenError);
    await expect(api.post("/stocks/600519.SH/analyze/async", {})).rejects.toBeInstanceOf(AuthWriteFrozenError);
    expect(fetchMock).toHaveBeenCalledTimes(1);

    authResponse.resolve(new Response(JSON.stringify(userB), { status: 200 }));
    await waitFor(() => expect(screen.getByText("authed|user-b|ops-hidden|/ops?tab=audit")).toBeInTheDocument());
    expect(fetchMock.mock.calls.filter(([input]) => String(input).includes("/auth/me"))).toHaveLength(1);
  });

  it("focus 同拍合并为一次有界 /auth/me，无 interval；同属主时保留私有 cache", async () => {
    vi.stubGlobal("BroadcastChannel", undefined);
    const client = queryClient();
    client.setQueryData(AUTH_ME_KEY, userA);
    client.setQueryData(["portfolio", "private"], { owner: "A" });
    const authResponse = deferred<Response>();
    const fetchMock = vi.fn(() => authResponse.promise);
    vi.stubGlobal("fetch", fetchMock);
    const intervalSpy = vi.spyOn(window, "setInterval");
    const view = renderAuth(client, "/portfolio");

    act(() => {
      window.dispatchEvent(new Event("focus"));
      window.dispatchEvent(new Event("focus"));
    });
    expect(fetchMock).toHaveBeenCalledTimes(1);
    await act(async () => {
      authResponse.resolve(new Response(JSON.stringify(userA), { status: 200 }));
      await Promise.resolve();
      await Promise.resolve();
    });
    expect(screen.getByText("authed|admin-a|ops-visible|/portfolio")).toBeInTheDocument();
    expect(client.getQueryData(["portfolio", "private"])).toEqual({ owner: "A" });
    expect(intervalSpy).not.toHaveBeenCalled();

    view.unmount();
    window.dispatchEvent(new Event("focus"));
    expect(fetchMock).toHaveBeenCalledTimes(1);
    client.setQueryData(AUTH_ME_KEY, userA);
    window.dispatchEvent(new CustomEvent("api:unauthorized", {
      detail: { generation: getAuthGeneration(), category: "protected" },
    }));
    expect(client.getQueryData(AUTH_ME_KEY)).toEqual(userA);
  });

  it("focus 对账遇已撤销 session 的 401 时清私有 cache 并收敛 guest", async () => {
    vi.stubGlobal("BroadcastChannel", undefined);
    const client = queryClient();
    client.setQueryData(AUTH_ME_KEY, userA);
    client.setQueryData(["decision", "private"], { owner: "A" });
    vi.stubGlobal("fetch", vi.fn(async () => new Response(JSON.stringify({ detail: "session revoked" }), { status: 401 })));
    renderAuth(client, "/decision");

    act(() => window.dispatchEvent(new Event("focus")));
    await waitFor(() => expect(screen.getByText("guest|none|ops-hidden|/decision")).toBeInTheDocument());
    expect(client.getQueryData(["decision", "private"])).toBeUndefined();
    expect(client.getQueryData(AUTH_ME_KEY)).toBeNull();
  });
});
