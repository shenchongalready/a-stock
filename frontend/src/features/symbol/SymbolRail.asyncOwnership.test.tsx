import type { ReactNode } from "react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, fireEvent, render, renderHook, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";
import { QuoteProvider } from "@/api/quote-center";
import { useLlmChat } from "@/api/hooks/symbol";
import { SymbolRail } from "./SymbolRail";

const toast = vi.hoisted(() => ({ success: vi.fn(), error: vi.fn(), info: vi.fn() }));
vi.mock("sonner", () => ({ toast }));

function json(body: unknown) {
  return new Response(JSON.stringify(body), { status: 200, headers: { "Content-Type": "application/json" } });
}

function chatResponse(content: string) {
  return json({ content, model: "audit-model", provider: "audit-provider", audit_id: "audit-012a", latency_ms: 12 });
}

function makeWrapper(client: QueryClient) {
  return function Wrapper({ children }: { children: ReactNode }) {
    return (
      <QueryClientProvider client={client}>
        <MemoryRouter>
          <QuoteProvider>{children}</QuoteProvider>
        </MemoryRouter>
      </QueryClientProvider>
    );
  };
}

describe("SymbolRail · 副驾异步归属", () => {
  afterEach(() => {
    vi.unstubAllGlobals();
    toast.error.mockReset();
  });

  it("A 延迟响应切 B 会取消传输、清空 pending，B 可立即新问且拒绝 A marker", async () => {
    let releaseA!: (response: Response) => void;
    const pendingA = new Promise<Response>((resolve) => { releaseA = resolve; });
    let aSignal: AbortSignal | null | undefined;
    let aborts = 0;
    const posts: string[] = [];
    vi.stubGlobal("fetch", vi.fn(async (_input: RequestInfo | URL, init?: RequestInit) => {
      if (init?.method !== "POST") return json([]);
      const body = JSON.parse(String(init.body)) as { prompt: string };
      posts.push(body.prompt);
      if (body.prompt.includes("600519.SH")) {
        aSignal = init.signal;
        init.signal?.addEventListener("abort", () => { aborts += 1; }, { once: true });
        return pendingA;
      }
      return chatResponse("B_SYMBOL_MARKER");
    }));

    const client = new QueryClient({ defaultOptions: { queries: { retry: false, staleTime: Infinity }, mutations: { retry: false } } });
    client.setQueryData(["watchlist", null], []);
    const view = render(<SymbolRail code="600519.SH" />, { wrapper: makeWrapper(client) });

    fireEvent.change(screen.getByLabelText("研判副驾提问"), { target: { value: "风险" } });
    fireEvent.click(screen.getByRole("button", { name: "发送" }));
    await waitFor(() => expect(posts).toHaveLength(1));
    expect(screen.getByRole("button", { name: "思考中…" })).toBeDisabled();

    view.rerender(<SymbolRail code="000001.SZ" />);
    await waitFor(() => expect(aborts).toBe(1));
    expect(aSignal?.aborted).toBe(true);
    expect(screen.getByLabelText("研判副驾提问")).toHaveValue("");
    expect(screen.queryByRole("button", { name: "思考中…" })).not.toBeInTheDocument();

    fireEvent.change(screen.getByLabelText("研判副驾提问"), { target: { value: "资金" } });
    expect(screen.getByRole("button", { name: "发送" })).not.toBeDisabled();
    fireEvent.click(screen.getByRole("button", { name: "发送" }));
    expect(await screen.findByText("B_SYMBOL_MARKER")).toBeInTheDocument();
    expect(posts).toEqual(["关于 600519.SH:风险", "关于 000001.SZ:资金"]);

    await act(async () => {
      releaseA(chatResponse("A_STALE_MARKER"));
      await Promise.resolve();
    });
    expect(screen.queryByText("A_STALE_MARKER")).not.toBeInTheDocument();
    expect(screen.getByText("B_SYMBOL_MARKER")).toBeInTheDocument();
    expect(toast.error).not.toHaveBeenCalled();

    view.rerender(<SymbolRail code="600519.SH" />);
    expect(screen.getByLabelText("研判副驾提问")).toHaveValue("");
    expect(screen.queryByText("B_SYMBOL_MARKER")).not.toBeInTheDocument();
  });

  it("卸载会取消在途副驾请求，迟到响应不触发失败 toast", async () => {
    let release!: (response: Response) => void;
    const pending = new Promise<Response>((resolve) => { release = resolve; });
    let signal: AbortSignal | null | undefined;
    vi.stubGlobal("fetch", vi.fn(async (_input: RequestInfo | URL, init?: RequestInit) => {
      if (init?.method !== "POST") return json([]);
      signal = init.signal;
      return pending;
    }));

    const client = new QueryClient({ defaultOptions: { queries: { retry: false, staleTime: Infinity }, mutations: { retry: false } } });
    client.setQueryData(["watchlist", null], []);
    const view = render(<SymbolRail code="600519.SH" />, { wrapper: makeWrapper(client) });
    fireEvent.change(screen.getByLabelText("研判副驾提问"), { target: { value: "基本面" } });
    fireEvent.click(screen.getByRole("button", { name: "发送" }));
    await waitFor(() => expect(signal).toBeDefined());

    view.unmount();
    expect(signal?.aborted).toBe(true);
    await act(async () => {
      release(chatResponse("UNMOUNTED_STALE_MARKER"));
      await Promise.resolve();
    });
    expect(toast.error).not.toHaveBeenCalled();
  });

  it("同标的新请求取代旧请求时也会取消旧传输，只有最新 requestId 可落数据", async () => {
    const releases: Array<(response: Response) => void> = [];
    const signals: Array<AbortSignal | null | undefined> = [];
    vi.stubGlobal("fetch", vi.fn(async (_input: RequestInfo | URL, init?: RequestInit) => {
      signals.push(init?.signal);
      return await new Promise<Response>((resolve) => { releases.push(resolve); });
    }));
    const client = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } });
    const hookWrapper = ({ children }: { children: ReactNode }) => (
      <QueryClientProvider client={client}>{children}</QueryClientProvider>
    );
    const { result } = renderHook(() => useLlmChat("600519.SH"), { wrapper: hookWrapper });

    act(() => result.current.mutate({ prompt: "first" }));
    await waitFor(() => expect(releases).toHaveLength(1));
    act(() => result.current.mutate({ prompt: "second" }));
    await waitFor(() => expect(releases).toHaveLength(2));
    expect(signals[0]?.aborted).toBe(true);
    expect(signals[1]?.aborted).toBe(false);

    await act(async () => {
      releases[1](chatResponse("LATEST_MARKER"));
      await Promise.resolve();
    });
    await waitFor(() => expect(result.current.data?.content).toBe("LATEST_MARKER"));
    await act(async () => {
      releases[0](chatResponse("REPLACED_MARKER"));
      await Promise.resolve();
    });
    expect(result.current.data?.content).toBe("LATEST_MARKER");
    expect(toast.error).not.toHaveBeenCalled();
  });
});
