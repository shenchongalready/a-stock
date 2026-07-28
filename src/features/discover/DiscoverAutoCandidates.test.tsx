import type { ReactNode } from "react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { DiscoverThemes } from "./DiscoverThemes";

const authState = vi.hoisted(() => ({
  current: { status: "authed", role: "ADMIN", user: null } as {
    status: "loading" | "authed" | "guest";
    role: string | null;
    user: null;
  },
}));
vi.mock("@/app/auth", () => ({ useAuth: () => authState.current }));
vi.mock("sonner", () => ({ toast: { error: vi.fn(), success: vi.fn() } }));

const systemTheme = { id: 1, name: "AI 算力", kind: "SYSTEM", status: "ACTIVE", member_count: 10, avg_pct_chg: 1.2 };
const candidate = (id: number) => ({
  id,
  name: `候选 ${id}`,
  kind: "AUTO",
  status: "ACTIVE",
  category: "测试赛道",
  description: `服务端顺序 ${id}`,
  member_count: id % 7,
  avg_pct_chg: id % 2 ? 1.2 : null,
});

function makeClient() {
  return new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } });
}

function Shell({ client, children }: { client: QueryClient; children: ReactNode }) {
  return <QueryClientProvider client={client}>{children}</QueryClientProvider>;
}

function response(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
}

function mutableApi(initialCandidates: ReturnType<typeof candidate>[]) {
  let candidates = initialCandidates;
  let themes: Array<Record<string, unknown>> = [systemTheme];
  const requests: string[] = [];
  const fetch = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = new URL(String(input));
    requests.push(`${init?.method ?? "GET"} ${url.pathname}${url.search}`);
    if (url.pathname === "/api/themes") return response(themes);
    if (url.pathname === "/api/admin/themes/auto-candidates") {
      const limit = Number(url.searchParams.get("limit"));
      const offset = Number(url.searchParams.get("offset"));
      return response({ rows: candidates.slice(offset, offset + limit), total: candidates.length, limit, offset });
    }
    const match = url.pathname.match(/^\/api\/admin\/themes\/(\d+)\/(adopt|reject)$/);
    if (match) {
      const id = Number(match[1]);
      const found = candidates.find((item) => item.id === id);
      if (!found) return response({ detail: "RAW missing" }, 404);
      candidates = candidates.filter((item) => item.id !== id);
      if (match[2] === "adopt") {
        const adopted = { ...found, kind: "SYSTEM" as const };
        themes = [...themes, adopted];
        return response(adopted);
      }
      return response({ ...found, status: "ARCHIVED" });
    }
    throw new Error(`unexpected ${url.pathname}`);
  });
  return { fetch, requests };
}

describe("DiscoverThemes · K-31 ADMIN 候选", () => {
  afterEach(() => {
    vi.unstubAllGlobals();
    authState.current = { status: "authed", role: "ADMIN", user: null };
  });

  it("ADMIN 冷挂载同时发普通 themes 与一条有界候选 GET", async () => {
    let resolveThemes!: (value: Response) => void;
    let resolveCandidates!: (value: Response) => void;
    const themesPending = new Promise<Response>((done) => { resolveThemes = done; });
    const candidatesPending = new Promise<Response>((done) => { resolveCandidates = done; });
    const fetchMock = vi.fn((input: RequestInfo | URL) =>
      new URL(String(input)).pathname.includes("auto-candidates") ? candidatesPending : themesPending);
    vi.stubGlobal("fetch", fetchMock);
    render(<DiscoverThemes />, { wrapper: ({ children }) => <Shell client={makeClient()}>{children}</Shell> });
    await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(2));
    const urls = fetchMock.mock.calls.map(([input]) => new URL(String(input)));
    expect(urls.map((url) => url.pathname).sort()).toEqual(["/api/admin/themes/auto-candidates", "/api/themes"]);
    expect(Object.fromEntries(urls.find((url) => url.pathname.includes("auto-candidates"))!.searchParams)).toEqual({ status: "ACTIVE", limit: "50", offset: "0" });
    await act(async () => {
      resolveThemes(response([systemTheme]));
      resolveCandidates(response({ rows: [candidate(3)], total: 1, limit: 50, offset: 0 }));
    });
    expect(await screen.findByText("候选 3")).toBeVisible();
  });

  it.each([
    ["USER", "authed"],
    [null, "guest"],
    ["ADMIN", "loading"],
  ] as const)("role=%s status=%s 时候选 GET/分组/动作均为 0", async (role, status) => {
    authState.current = { status, role, user: null };
    const fetchMock = vi.fn((_input: RequestInfo | URL, _init?: RequestInit) => Promise.resolve(response([systemTheme])));
    vi.stubGlobal("fetch", fetchMock);
    render(<DiscoverThemes />, { wrapper: ({ children }) => <Shell client={makeClient()}>{children}</Shell> });
    await screen.findByText("AI 算力");
    expect(fetchMock.mock.calls.some(([input]) => String(input).includes("auto-candidates"))).toBe(false);
    expect(screen.queryByRole("region", { name: "待收养候选" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "收养" })).not.toBeInTheDocument();
  });

  it("ADMIN→角色对账/USER 会卸载候选、取消在途 GET 且不残留旧 DOM", async () => {
    let candidateSignal: AbortSignal | undefined;
    const fetchMock = vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
      if (!String(input).includes("auto-candidates")) return Promise.resolve(response([systemTheme]));
      candidateSignal = init?.signal as AbortSignal;
      return new Promise<Response>((_resolve, reject) => {
        candidateSignal?.addEventListener("abort", () => reject(new DOMException("Aborted", "AbortError")), { once: true });
      });
    });
    vi.stubGlobal("fetch", fetchMock);
    const client = makeClient();
    const view = render(<DiscoverThemes />, { wrapper: ({ children }) => <Shell client={client}>{children}</Shell> });
    await waitFor(() => expect(candidateSignal).toBeDefined());
    authState.current = { status: "loading", role: "ADMIN", user: null };
    view.rerender(<DiscoverThemes />);
    await waitFor(() => expect(candidateSignal?.aborted).toBe(true));
    expect(screen.queryByRole("region", { name: "待收养候选" })).not.toBeInTheDocument();
    authState.current = { status: "authed", role: "USER", user: null };
    view.rerender(<DiscoverThemes />);
    expect(screen.queryByText(/候选/)).not.toBeInTheDocument();
  });

  it("51 条保持服务端原序并按 50/1 真分页", async () => {
    const api = mutableApi(Array.from({ length: 51 }, (_, index) => candidate(51 - index)));
    vi.stubGlobal("fetch", api.fetch);
    render(<DiscoverThemes />, { wrapper: ({ children }) => <Shell client={makeClient()}>{children}</Shell> });
    expect(await screen.findByText("显示 1–50 / 共 51 个候选")).toBeVisible();
    const firstPage = screen.getByRole("region", { name: "待收养候选" });
    expect(within(firstPage).getAllByRole("button", { name: "收养" })).toHaveLength(50);
    expect(within(firstPage).queryByRole("button", { name: /编辑|成分|入池/ })).not.toBeInTheDocument();
    expect(within(firstPage).getAllByRole("listitem")[0]).toHaveTextContent("候选 51");
    fireEvent.click(within(firstPage).getByRole("button", { name: "下一页" }));
    expect(await screen.findByText("显示 51–51 / 共 51 个候选")).toBeVisible();
    expect(within(firstPage).getAllByRole("button", { name: "收养" })).toHaveLength(1);
    expect(within(firstPage).getByRole("listitem")).toHaveTextContent("候选 1");
  });

  it("收养经确认后刷新候选页族与普通 themes，AUTO 变 SYSTEM", async () => {
    const api = mutableApi([candidate(9)]);
    vi.stubGlobal("fetch", api.fetch);
    render(<DiscoverThemes />, { wrapper: ({ children }) => <Shell client={makeClient()}>{children}</Shell> });
    const row = (await screen.findByText("候选 9")).closest("li")!;
    fireEvent.click(within(row).getByRole("button", { name: "收养" }));
    expect(screen.getByRole("dialog", { name: "收养候选主题" })).toBeVisible();
    fireEvent.click(screen.getByRole("button", { name: "确认收养" }));
    expect(await screen.findByText("暂无待收养候选")).toBeVisible();
    await waitFor(() => expect(screen.getAllByText("候选 9")).toHaveLength(1));
    expect(api.requests.filter((request) => request.startsWith("POST "))).toEqual(["POST /api/admin/themes/9/adopt"]);
    expect(api.requests.filter((request) => request.startsWith("GET /api/themes"))).toHaveLength(2);
  });

  it("拒绝末页最后一项后只归一一次到上一合法页", async () => {
    const api = mutableApi(Array.from({ length: 51 }, (_, index) => candidate(51 - index)));
    vi.stubGlobal("fetch", api.fetch);
    render(<DiscoverThemes />, { wrapper: ({ children }) => <Shell client={makeClient()}>{children}</Shell> });
    fireEvent.click(await screen.findByRole("button", { name: "下一页" }));
    const lastRow = (await screen.findByText("候选 1")).closest("li")!;
    fireEvent.click(within(lastRow).getByRole("button", { name: "拒绝" }));
    fireEvent.click(screen.getByRole("button", { name: "确认拒绝" }));
    expect(await screen.findByText("显示 1–50 / 共 50 个候选")).toBeVisible();
    const offsets = api.requests
      .filter((request) => request.startsWith("GET /api/admin/themes/auto-candidates"))
      .map((request) => new URL(`http://test${request.slice(4)}`).searchParams.get("offset"));
    expect(offsets).toEqual(["0", "50", "50", "0"]);
    expect(api.requests.filter((request) => request === "POST /api/admin/themes/1/reject")).toHaveLength(1);
  });
});
