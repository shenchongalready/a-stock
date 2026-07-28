import type { ReactNode } from "react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, render, renderHook, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";
import { areAuthWritesFrozen, createLoginSubmission, resetAuthCoordinatorForTests } from "@/api/authCoordinator";
import { AUTH_ME_KEY, useLogin } from "@/api/hooks/auth";
import { AuthProvider } from "./auth";
import { AUTH_EPOCH_STORAGE_KEY } from "./authEpoch";

const userA = { id: 1, username: "admin-a", display_name: "A", email: null, role: "ADMIN", status: "active" };
const userB = { id: 2, username: "user-b", display_name: "B", email: null, role: "USER", status: "active" };
const userC = { id: 3, username: "user-c", display_name: "C", email: null, role: "USER", status: "active" };

function deferred<T>() {
  let resolve!: (value: T) => void;
  const promise = new Promise<T>((done) => { resolve = done; });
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

function renderAuth(client: QueryClient) {
  return render(
    <QueryClientProvider client={client}>
      <AuthProvider><MemoryRouter><div>auth</div></MemoryRouter></AuthProvider>
    </QueryClientProvider>,
  );
}

function emitEpoch(epoch: string) {
  window.dispatchEvent(new StorageEvent("storage", {
    key: AUTH_EPOCH_STORAGE_KEY,
    newValue: JSON.stringify({ type: "auth-epoch", epoch }),
  }));
}

afterEach(() => {
  resetAuthCoordinatorForTests();
  vi.unstubAllGlobals();
});

describe("auth reconcile immutable identity", () => {
  it.each(["late-200", "late-401"])("focus A pending → epoch B；旧请求 %s 晚返仍最终 B", async (ending) => {
    vi.stubGlobal("BroadcastChannel", undefined);
    const client = queryClient();
    client.setQueryData(AUTH_ME_KEY, userA);
    const focusA = deferred<Response>();
    const epochB = deferred<Response>();
    const calls: AbortSignal[] = [];
    vi.stubGlobal("fetch", vi.fn((_input: RequestInfo | URL, init?: RequestInit) => {
      calls.push(init?.signal as AbortSignal);
      return calls.length === 1 ? focusA.promise : epochB.promise;
    }));
    renderAuth(client);
    act(() => window.dispatchEvent(new Event("focus")));
    await waitFor(() => expect(calls).toHaveLength(1));
    act(() => emitEpoch("epoch-b"));
    await waitFor(() => expect(calls).toHaveLength(2));
    expect(calls[0]?.aborted).toBe(true);

    epochB.resolve(new Response(JSON.stringify(userB), { status: 200 }));
    await waitFor(() => expect(client.getQueryData(AUTH_ME_KEY)).toEqual(userB));
    focusA.resolve(ending === "late-200"
      ? new Response(JSON.stringify(userA), { status: 200 })
      : new Response(JSON.stringify({ detail: "old A" }), { status: 401 }));
    await act(async () => { await Promise.resolve(); await Promise.resolve(); });
    expect(client.getQueryData(AUTH_ME_KEY)).toEqual(userB);
    expect(areAuthWritesFrozen()).toBe(false);
  });

  it.each(["b-first", "c-first"])("epoch B pending → epoch C，%s 乱序返回也只接受 C", async (order) => {
    vi.stubGlobal("BroadcastChannel", undefined);
    const client = queryClient();
    client.setQueryData(AUTH_ME_KEY, userA);
    const epochB = deferred<Response>();
    const epochC = deferred<Response>();
    const calls: AbortSignal[] = [];
    vi.stubGlobal("fetch", vi.fn((_input: RequestInfo | URL, init?: RequestInit) => {
      calls.push(init?.signal as AbortSignal);
      return calls.length === 1 ? epochB.promise : epochC.promise;
    }));
    renderAuth(client);
    act(() => emitEpoch("epoch-b"));
    await waitFor(() => expect(calls).toHaveLength(1));
    act(() => emitEpoch("epoch-c"));
    await waitFor(() => expect(calls).toHaveLength(2));
    expect(calls[0]?.aborted).toBe(true);

    if (order === "b-first") {
      epochB.resolve(new Response(JSON.stringify(userB), { status: 200 }));
      await act(async () => { await Promise.resolve(); await Promise.resolve(); });
      expect(areAuthWritesFrozen()).toBe(true);
      epochC.resolve(new Response(JSON.stringify(userC), { status: 200 }));
    } else {
      epochC.resolve(new Response(JSON.stringify(userC), { status: 200 }));
      await waitFor(() => expect(client.getQueryData(AUTH_ME_KEY)).toEqual(userC));
      epochB.resolve(new Response(JSON.stringify(userB), { status: 200 }));
    }
    await waitFor(() => expect(client.getQueryData(AUTH_ME_KEY)).toEqual(userC));
    await act(async () => { await Promise.resolve(); await Promise.resolve(); });
    expect(client.getQueryData(AUTH_ME_KEY)).toEqual(userC);
    expect(areAuthWritesFrozen()).toBe(false);
  });

  it("相同 epoch 重复事件只发一个 GET", async () => {
    vi.stubGlobal("BroadcastChannel", undefined);
    const client = queryClient();
    client.setQueryData(AUTH_ME_KEY, userA);
    const response = deferred<Response>();
    const fetchMock = vi.fn(() => response.promise);
    vi.stubGlobal("fetch", fetchMock);
    renderAuth(client);
    act(() => { emitEpoch("same-epoch"); emitEpoch("same-epoch"); });
    expect(fetchMock).toHaveBeenCalledTimes(1);
    response.resolve(new Response(JSON.stringify(userB), { status: 200 }));
    await waitFor(() => expect(areAuthWritesFrozen()).toBe(false));
  });

  it("同拍重复 focus 合并一个 GET；卸载中止 controller 并释放 listener", async () => {
    vi.stubGlobal("BroadcastChannel", undefined);
    const client = queryClient();
    client.setQueryData(AUTH_ME_KEY, userA);
    const response = deferred<Response>();
    let signal: AbortSignal | undefined;
    const fetchMock = vi.fn((_input: RequestInfo | URL, init?: RequestInit) => {
      signal = init?.signal ?? undefined;
      return response.promise;
    });
    vi.stubGlobal("fetch", fetchMock);
    const view = renderAuth(client);
    act(() => { window.dispatchEvent(new Event("focus")); window.dispatchEvent(new Event("focus")); });
    expect(fetchMock).toHaveBeenCalledTimes(1);
    view.unmount();
    expect(signal?.aborted).toBe(true);
    window.dispatchEvent(new Event("focus"));
    emitEpoch("after-unmount");
    expect(fetchMock).toHaveBeenCalledTimes(1);
    response.resolve(new Response(JSON.stringify(userA), { status: 200 }));
    await act(async () => { await Promise.resolve(); await Promise.resolve(); });
  });

  it("Cookie intent 在途合并多个 focus/epoch，settle 后只按最终身份对账一次", async () => {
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
      emitEpoch("epoch-b");
      emitEpoch("epoch-c");
      window.dispatchEvent(new Event("focus"));
    });
    expect(meCalls).toBe(0);
    login.resolve(new Response(JSON.stringify({ user: userB }), { status: 200 }));
    await waitFor(() => expect(meCalls).toBe(1));
    await waitFor(() => expect(areAuthWritesFrozen()).toBe(false));
    expect(client.getQueryData(AUTH_ME_KEY)).toEqual(userB);
  });
});
