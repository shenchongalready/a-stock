import { useEffect } from "react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";

const routeChunkMocks = vi.hoisted(() => ({
  preload: vi.fn(() => Promise.resolve({ default: () => null })),
}));

vi.mock("./routeChunks", () => ({ preloadRouteChunk: routeChunkMocks.preload }));

import { AuthProvider, RequireAuth } from "./auth";

function ProtectedDataConsumer() {
  useEffect(() => {
    void fetch("/api/protected-data");
  }, []);
  return <div>protected page mounted</div>;
}

afterEach(() => {
  routeChunkMocks.preload.mockClear();
  vi.unstubAllGlobals();
  document.cookie = "a_stock_csrf=; Max-Age=0; path=/";
});

describe("RequireAuth route chunk 预取", () => {
  it("纯新访客无 CSRF cookie 时不预取受保护 chunk", async () => {
    document.cookie = "a_stock_csrf=; Max-Age=0; path=/";
    const fetchMock = vi.fn(() => new Promise<Response>(() => {}));
    vi.stubGlobal("fetch", fetchMock);
    const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });

    const view = render(
      <QueryClientProvider client={queryClient}>
        <AuthProvider>
          <MemoryRouter initialEntries={["/decision"]}>
            <RequireAuth>
              <ProtectedDataConsumer />
            </RequireAuth>
          </MemoryRouter>
        </AuthProvider>
      </QueryClientProvider>,
    );

    await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(1));
    expect(routeChunkMocks.preload).not.toHaveBeenCalled();
    expect(screen.queryByText("protected page mounted")).not.toBeInTheDocument();
    view.unmount();
    queryClient.clear();
  });

  it("auth loading 期预取当前 path，但鉴权完成前不挂载页面/不发页面数据请求", async () => {
    document.cookie = "a_stock_csrf=preload-hint; path=/";
    let resolveAuth!: (response: Response) => void;
    const authResponse = new Promise<Response>((resolve) => {
      resolveAuth = resolve;
    });
    const fetchMock = vi.fn((input: RequestInfo | URL) => {
      const url = String(input instanceof Request ? input.url : input);
      if (url.includes("/auth/me")) return authResponse;
      return Promise.resolve(new Response(JSON.stringify({ ok: true }), { status: 200 }));
    });
    vi.stubGlobal("fetch", fetchMock);
    const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });

    render(
      <QueryClientProvider client={queryClient}>
        <AuthProvider>
          <MemoryRouter initialEntries={["/decision"]}>
            <RequireAuth>
              <ProtectedDataConsumer />
            </RequireAuth>
          </MemoryRouter>
        </AuthProvider>
      </QueryClientProvider>,
    );

    await waitFor(() => expect(routeChunkMocks.preload).toHaveBeenCalledWith("/decision"));
    await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(1));
    expect(String(fetchMock.mock.calls[0]?.[0])).toContain("/api/auth/me");
    expect(screen.queryByText("protected page mounted")).not.toBeInTheDocument();
    expect(fetchMock.mock.calls.some(([input]) => String(input).includes("/api/protected-data"))).toBe(false);

    resolveAuth(
      new Response(
        JSON.stringify({ id: 1, username: "tester", display_name: "Tester", email: null, role: "user", status: "active" }),
        { status: 200, headers: { "Content-Type": "application/json" } },
      ),
    );
    await waitFor(() => expect(screen.getByText("protected page mounted")).toBeInTheDocument());
    await waitFor(() =>
      expect(fetchMock.mock.calls.some(([input]) => String(input).includes("/api/protected-data"))).toBe(true),
    );
    queryClient.clear();
  });
});
