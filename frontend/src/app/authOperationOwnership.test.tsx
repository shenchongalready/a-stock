import type { ReactNode } from "react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, render, renderHook, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";

const toastMocks = vi.hoisted(() => ({ success: vi.fn(), error: vi.fn() }));
vi.mock("sonner", () => ({ toast: toastMocks }));

import { areAuthWritesFrozen, createLoginSubmission, resetAuthCoordinatorForTests } from "@/api/authCoordinator";
import { AUTH_ME_KEY, useLogin, useLogout } from "@/api/hooks/auth";
import { AuthProvider, useAuth } from "./auth";
import { AUTH_EPOCH_STORAGE_KEY } from "./authEpoch";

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
  return <div>{auth.status}|{auth.user?.username ?? "none"}|{(auth.role ?? "").toLowerCase()}</div>;
}

function renderAuth(client: QueryClient) {
  return render(
    <QueryClientProvider client={client}>
      <AuthProvider><MemoryRouter><AuthProbe /></MemoryRouter></AuthProvider>
    </QueryClientProvider>,
  );
}

afterEach(() => {
  toastMocks.success.mockClear();
  toastMocks.error.mockClear();
  resetAuthCoordinatorForTests();
  vi.unstubAllGlobals();
});

describe("auth operation ownership", () => {
  it.each(["late-user", "late-401"])("focus 旧 /auth/me(%s) 晚于 B login 也不能覆盖 B", async (ending) => {
    vi.stubGlobal("BroadcastChannel", undefined);
    const client = queryClient();
    client.setQueryData(AUTH_ME_KEY, userA);
    const oldMe = deferred<Response>();
    let meCalls = 0;
    vi.stubGlobal("fetch", vi.fn((input: RequestInfo | URL) => {
      if (String(input).includes("/auth/me")) { meCalls += 1; return oldMe.promise; }
      return Promise.resolve(new Response(JSON.stringify({ user: userB }), { status: 200 }));
    }));
    renderAuth(client);
    act(() => window.dispatchEvent(new Event("focus")));
    await waitFor(() => expect(meCalls).toBe(1));

    const { result } = renderHook(() => useLogin(), { wrapper: wrapper(client) });
    act(() => result.current.mutate(createLoginSubmission("user-b", "opaque-b")));
    await waitFor(() => expect(client.getQueryData(AUTH_ME_KEY)).toEqual(userB));
    oldMe.resolve(ending === "late-user"
      ? new Response(JSON.stringify(userA), { status: 200 })
      : new Response(JSON.stringify({ detail: "old A expired" }), { status: 401 }));
    await act(async () => { await Promise.resolve(); await Promise.resolve(); });
    expect(screen.getByText("authed|user-b|user")).toBeInTheDocument();
    expect(areAuthWritesFrozen()).toBe(false);
  });

  it("epoch reconcile 与 login 交错时旧对账不能覆盖 B 或提前解冻", async () => {
    vi.stubGlobal("BroadcastChannel", undefined);
    const client = queryClient();
    client.setQueryData(AUTH_ME_KEY, userA);
    const oldMe = deferred<Response>();
    const login = deferred<Response>();
    let meCalls = 0;
    vi.stubGlobal("fetch", vi.fn((input: RequestInfo | URL) => {
      if (String(input).includes("/auth/me")) { meCalls += 1; return oldMe.promise; }
      return login.promise;
    }));
    renderAuth(client);
    act(() => window.dispatchEvent(new StorageEvent("storage", {
      key: AUTH_EPOCH_STORAGE_KEY,
      newValue: JSON.stringify({ type: "auth-epoch", epoch: "remote-before-b" }),
    })));
    await waitFor(() => expect(meCalls).toBe(1));
    const { result } = renderHook(() => useLogin(), { wrapper: wrapper(client) });
    act(() => result.current.mutate(createLoginSubmission("user-b", "opaque-b")));
    oldMe.resolve(new Response(JSON.stringify(userA), { status: 200 }));
    await act(async () => { await Promise.resolve(); await Promise.resolve(); });
    expect(areAuthWritesFrozen()).toBe(true);
    expect(client.getQueryData(AUTH_ME_KEY)).toBeNull();
    login.resolve(new Response(JSON.stringify({ user: userB }), { status: 200 }));
    await waitFor(() => expect(client.getQueryData(AUTH_ME_KEY)).toEqual(userB));
    expect(areAuthWritesFrozen()).toBe(false);
    expect(meCalls).toBe(1);
  });

  it("Cookie intent 在途时 focus 合并等待，settle 后只对账一次", async () => {
    vi.stubGlobal("BroadcastChannel", undefined);
    const client = queryClient();
    client.setQueryData(AUTH_ME_KEY, userA);
    const login = deferred<Response>();
    let meCalls = 0;
    vi.stubGlobal("fetch", vi.fn((input: RequestInfo | URL) => {
      if (String(input).includes("/auth/me")) {
        meCalls += 1;
        return Promise.resolve(new Response(JSON.stringify(userB), { status: 200 }));
      }
      return login.promise;
    }));
    renderAuth(client);
    const { result } = renderHook(() => useLogin(), { wrapper: wrapper(client) });
    act(() => result.current.mutate(createLoginSubmission("user-b", "opaque-b")));
    await waitFor(() => expect(areAuthWritesFrozen()).toBe(true));
    act(() => {
      window.dispatchEvent(new Event("focus"));
      window.dispatchEvent(new Event("focus"));
    });
    expect(meCalls).toBe(0);
    login.resolve(new Response(JSON.stringify({ user: userB }), { status: 200 }));
    await waitFor(() => expect(meCalls).toBe(1));
    await waitFor(() => expect(areAuthWritesFrozen()).toBe(false));
    expect(client.getQueryData(AUTH_ME_KEY)).toEqual(userB);
  });

  it.each([401, 403])("logout 成功后 B login %i：一次实况对账并可重试", async (status) => {
    vi.stubGlobal("BroadcastChannel", undefined);
    const client = queryClient();
    client.setQueryData(AUTH_ME_KEY, userA);
    let loginAttempts = 0;
    let meCalls = 0;
    let cookieUser: typeof userB | null = userA;
    vi.stubGlobal("fetch", vi.fn((input: RequestInfo | URL) => {
      const url = String(input);
      if (url.includes("/auth/logout")) {
        cookieUser = null;
        return Promise.resolve(new Response("{}", { status: 200 }));
      }
      if (url.includes("/auth/login")) {
        loginAttempts += 1;
        if (loginAttempts === 1) return Promise.resolve(new Response(JSON.stringify({ detail: "bad" }), { status }));
        cookieUser = userB;
        return Promise.resolve(new Response(JSON.stringify({ user: userB }), { status: 200 }));
      }
      meCalls += 1;
      return Promise.resolve(cookieUser
        ? new Response(JSON.stringify(cookieUser), { status: 200 })
        : new Response(JSON.stringify({ detail: "guest" }), { status: 401 }));
    }));
    renderAuth(client);
    const { result } = renderHook(() => ({ logout: useLogout(), login: useLogin() }), { wrapper: wrapper(client) });
    act(() => {
      result.current.logout.mutate();
      result.current.login.mutate(createLoginSubmission("user-b", "bad-b"));
    });
    await waitFor(() => expect(toastMocks.error).toHaveBeenCalledTimes(1));
    expect(client.getQueryData(AUTH_ME_KEY)).toBeNull();
    expect(meCalls).toBe(1);
    expect(areAuthWritesFrozen()).toBe(false);
    act(() => result.current.login.mutate(createLoginSubmission("user-b", "good-b")));
    await waitFor(() => expect(client.getQueryData(AUTH_ME_KEY)).toEqual(userB));
    expect(loginAttempts).toBe(2);
    expect(meCalls).toBe(1);
  });

  it("A login 成功、后发 B login 失败时一次对账保留真实 A session", async () => {
    vi.stubGlobal("BroadcastChannel", undefined);
    const client = queryClient();
    client.setQueryData(AUTH_ME_KEY, null);
    let cookieUser: typeof userA | null = null;
    let meCalls = 0;
    vi.stubGlobal("fetch", vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
      if (String(input).includes("/auth/me")) {
        meCalls += 1;
        return Promise.resolve(new Response(JSON.stringify(cookieUser), { status: cookieUser ? 200 : 401 }));
      }
      const body = JSON.parse(String(init?.body)) as { username_or_email: string };
      if (body.username_or_email === "admin-a") {
        cookieUser = userA;
        return Promise.resolve(new Response(JSON.stringify({ user: userA }), { status: 200 }));
      }
      return Promise.resolve(new Response(JSON.stringify({ detail: "bad B" }), { status: 401 }));
    }));
    const { result } = renderHook(() => ({ first: useLogin(), second: useLogin() }), { wrapper: wrapper(client) });
    renderAuth(client);
    act(() => {
      result.current.first.mutate(createLoginSubmission("admin-a", "a-secret"));
      result.current.second.mutate(createLoginSubmission("user-b", "b-secret"));
    });
    await waitFor(() => expect(toastMocks.error).toHaveBeenCalledTimes(1));
    expect(client.getQueryData(AUTH_ME_KEY)).toEqual(userA);
    expect(meCalls).toBe(1);
    expect(toastMocks.success).not.toHaveBeenCalled();
    expect(areAuthWritesFrozen()).toBe(false);
  });
});
