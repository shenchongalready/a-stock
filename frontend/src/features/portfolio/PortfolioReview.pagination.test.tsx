import { Profiler, type ReactNode } from "react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";
import { portfolioReviewPageSchema, type PortfolioReviewPage, type ReviewRow } from "@/api/schemas/portfolio";
import { shouldRetryQuery } from "@/app/providers";
import { PortfolioReview } from "./PortfolioReview";

function review(id: number, stockName = `复盘 ${id}`): ReviewRow {
  return { id, ts_code: `${String(id).padStart(6, "0")}.SH`, stock_name: stockName, side: id % 2 ? "买入" : "卖出", reason: "同日稳定顺序", review_date: "2026-07-21" };
}

function page(items: ReviewRow[], total: number, nextCursor: string | null): PortfolioReviewPage {
  return { items, total, limit: 50, has_more: nextCursor !== null, next_cursor: nextCursor };
}

function response(data: unknown, status = 200) {
  return new Response(JSON.stringify(data), { status, headers: { "Content-Type": "application/json" } });
}

function createClient() {
  return new QueryClient({ defaultOptions: { queries: { retry: shouldRetryQuery }, mutations: { retry: false } } });
}

function Providers({ client, children }: { client: QueryClient; children: ReactNode }) {
  return <MemoryRouter future={{ v7_startTransition: true, v7_relativeSplatPath: true }}><QueryClientProvider client={client}>{children}</QueryClientProvider></MemoryRouter>;
}

function renderReview(accountId = "account-A", client = createClient(), child?: ReactNode) {
  const view = render(child ?? <PortfolioReview accountId={accountId} />, {
    wrapper: ({ children }) => <Providers client={client}>{children}</Providers>,
  });
  return { ...view, client };
}

function reviewRequests(fetchMock: ReturnType<typeof vi.fn>) {
  return fetchMock.mock.calls.map((call) => new URL(String(call[0]), "http://localhost"));
}

async function measureReviewMount() {
  const durations: number[] = [];
  const client = createClient();
  const view = renderReview("account-A", client, (
    <Profiler id="review-page" onRender={(_id, _phase, duration) => durations.push(duration)}>
      <PortfolioReview accountId="account-A" />
    </Profiler>
  ));
  try {
    await waitFor(() => expect(view.container.querySelectorAll("[data-review-card]")).toHaveLength(50));
    expect(view.container.querySelectorAll("*").length).toBeLessThan(2000);
    expect(view.getByText("1–50 / 共 1000 条 · 第 1 页")).toBeInTheDocument();
    expect(durations.length).toBeGreaterThan(0);
    return Math.max(...durations);
  } finally {
    view.unmount();
    client.clear();
    cleanup();
  }
}

afterEach(() => {
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

describe("K-30 review page schema", () => {
  const valid = page([], 0, null);

  it("接受 strict 非 coercive envelope 与合法零", () => {
    expect(portfolioReviewPageSchema.parse(valid)).toEqual(valid);
    expect(portfolioReviewPageSchema.safeParse({ ...valid, extra: true }).success).toBe(false);
    expect(portfolioReviewPageSchema.safeParse([]).success).toBe(false);
  });

  it.each([null, "", false, true, "0", -1, 1.5])("拒绝非法 total %p", (total) => {
    expect(portfolioReviewPageSchema.safeParse({ ...valid, total }).success).toBe(false);
  });

  it.each([null, "", false, true, "50", 0, 101, 1.5])("拒绝非法 limit %p", (limit) => {
    expect(portfolioReviewPageSchema.safeParse({ ...valid, limit }).success).toBe(false);
  });

  it("has_more/cursor 不一致及超页 items 均 fail closed", () => {
    expect(portfolioReviewPageSchema.safeParse({ ...valid, has_more: true }).success).toBe(false);
    expect(portfolioReviewPageSchema.safeParse({ ...valid, next_cursor: "opaque" }).success).toBe(false);
    expect(portfolioReviewPageSchema.safeParse({ ...valid, items: Array.from({ length: 51 }, (_, i) => review(i + 1)) }).success).toBe(false);
  });
});

describe("PortfolioReview snapshot pagination", () => {
  it("空页诚实；缺账户时零 GET", async () => {
    const fetchMock = vi.fn(() => Promise.resolve(response(page([], 0, null))));
    vi.stubGlobal("fetch", fetchMock);
    const empty = renderReview();
    expect(await screen.findByText("暂无复盘")).toBeInTheDocument();
    expect(fetchMock).toHaveBeenCalledTimes(1);
    empty.unmount();
    empty.client.clear();

    const noAccountClient = createClient();
    render(<PortfolioReview />, { wrapper: ({ children }) => <Providers client={noAccountClient}>{children}</Providers> });
    await act(async () => Promise.resolve());
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });

  it("50/50/1 只透传 opaque cursor，不用 offset/长度猜末页；同日顺序与当前页 DOM 稳定", async () => {
    const first = Array.from({ length: 50 }, (_, i) => review(101 - i));
    const middle = Array.from({ length: 50 }, (_, i) => review(51 - i, i === 0 ? "服务端同日第一" : i === 1 ? "服务端同日第二" : `中页 ${i + 1}`));
    const last = [review(1, "末页唯一")];
    const fetchMock = vi.fn((input: RequestInfo | URL) => {
      const cursor = new URL(String(input), "http://localhost").searchParams.get("cursor");
      if (cursor === "opaque-page-2") return Promise.resolve(response(page(middle, 101, "opaque-page-3")));
      if (cursor === "opaque-page-3") return Promise.resolve(response(page(last, 101, null)));
      return Promise.resolve(response(page(first, 101, "opaque-page-2")));
    });
    vi.stubGlobal("fetch", fetchMock);
    const { client } = renderReview();

    await waitFor(() => expect(document.querySelectorAll("[data-review-card]")).toHaveLength(50));
    expect(screen.getByText("1–50 / 共 101 条 · 第 1 页")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "下一页" }));
    await screen.findByText("服务端同日第一");
    const middleCards = Array.from(document.querySelectorAll("[data-review-card]"));
    expect(middleCards).toHaveLength(50);
    expect(middleCards[0]).toHaveTextContent("服务端同日第一");
    expect(middleCards[1]).toHaveTextContent("服务端同日第二");
    fireEvent.click(screen.getByRole("button", { name: "下一页" }));
    expect(await screen.findByText("末页唯一")).toBeInTheDocument();
    expect(screen.getByText("101–101 / 共 101 条 · 第 3 页")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "下一页" })).toBeDisabled();
    expect(document.querySelectorAll("[data-review-card]")).toHaveLength(1);

    const urls = reviewRequests(fetchMock);
    expect(urls.map((url) => url.searchParams.get("cursor"))).toEqual([null, "opaque-page-2", "opaque-page-3"]);
    for (const url of urls) {
      expect(url.searchParams.get("paginated")).toBe("true");
      expect(url.searchParams.get("limit")).toBe("50");
      expect(url.searchParams.get("account_id")).toBe("account-A");
      expect(url.searchParams.has("offset")).toBe(false);
    }
    await waitFor(() => expect(client.getQueryCache().findAll({ queryKey: ["portfolio", "reviews"] })).toHaveLength(1));
    expect(client.getQueryCache().findAll({ queryKey: ["portfolio", "reviews"] })[0]?.queryKey).toEqual([
      "portfolio", "reviews", "account-A", 50, "opaque-page-3",
    ]);
  });

  it("服务端回显非请求 limit 时整页 fail closed，不截取或挂载富卡", async () => {
    const malformed = { items: Array.from({ length: 51 }, (_, i) => review(i + 1)), total: 51, limit: 100, has_more: false, next_cursor: null };
    vi.stubGlobal("fetch", vi.fn(() => Promise.resolve(response(malformed))));
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    renderReview("account-A", client);
    expect(await screen.findByText("复盘读取失败")).toBeInTheDocument();
    expect(document.querySelectorAll("[data-review-card]")).toHaveLength(0);
  });

  it("账户切换同步回首屏并 Abort 旧 account/cursor；迟到 A 不覆盖 B", async () => {
    let resolveA!: (value: Response) => void;
    let aSignal: AbortSignal | undefined;
    const fetchMock = vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
      const params = new URL(String(input), "http://localhost").searchParams;
      const account = params.get("account_id");
      if (account === "account-A" && params.get("cursor") === "account-A-page-2") {
        aSignal = init?.signal ?? undefined;
        return new Promise<Response>((resolve) => { resolveA = resolve; });
      }
      if (account === "account-A") return Promise.resolve(response(page([review(1, "A 第一页")], 51, "account-A-page-2")));
      return Promise.resolve(response(page([review(2, "B 当前页")], 1, null)));
    });
    vi.stubGlobal("fetch", fetchMock);
    const { rerender } = renderReview();
    await screen.findByText("A 第一页");
    fireEvent.click(screen.getByRole("button", { name: "下一页" }));
    await waitFor(() => expect(aSignal).toBeDefined());
    rerender(<PortfolioReview accountId="account-B" />);
    expect(await screen.findByText("B 当前页")).toBeInTheDocument();
    expect(aSignal?.aborted).toBe(true);
    resolveA(response(page([review(1, "A 迟到页")], 1, null)));
    await act(async () => Promise.resolve());
    expect(screen.queryByText("A 迟到页")).not.toBeInTheDocument();
    expect(reviewRequests(fetchMock).map((url) => [url.searchParams.get("account_id"), url.searchParams.get("cursor")])).toEqual([
      ["account-A", null], ["account-A", "account-A-page-2"], ["account-B", null],
    ]);
  });

  it("快速翻页可返回并 Abort 旧 cursor，旧响应不覆盖第一页", async () => {
    let resolveSecond!: (value: Response) => void;
    let secondSignal: AbortSignal | undefined;
    let firstCalls = 0;
    const fetchMock = vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
      const cursor = new URL(String(input), "http://localhost").searchParams.get("cursor");
      if (cursor === "opaque-next") {
        secondSignal = init?.signal ?? undefined;
        return new Promise<Response>((resolve) => { resolveSecond = resolve; });
      }
      firstCalls += 1;
      return Promise.resolve(response(page([review(1, `第一页 ${firstCalls}`)], 51, "opaque-next")));
    });
    vi.stubGlobal("fetch", fetchMock);
    renderReview();
    await screen.findByText("第一页 1");
    fireEvent.click(screen.getByRole("button", { name: "下一页" }));
    await waitFor(() => expect(secondSignal).toBeDefined());
    fireEvent.click(screen.getByRole("button", { name: "上一页" }));
    expect(await screen.findByText("第一页 2")).toBeInTheDocument();
    expect(secondSignal?.aborted).toBe(true);
    resolveSecond(response(page([review(51, "迟到中页")], 51, null)));
    await act(async () => Promise.resolve());
    expect(screen.queryByText("迟到中页")).not.toBeInTheDocument();
  });

  it("400 cursor 不重试并提供回到第一页，随后仅新增一次无 cursor GET", async () => {
    const fetchMock = vi.fn((input: RequestInfo | URL) => {
      const cursor = new URL(String(input), "http://localhost").searchParams.get("cursor");
      if (cursor) return Promise.resolve(response({ detail: "expired cursor raw" }, 400));
      return Promise.resolve(response(page([review(1, "第一页")], 51, "expired-opaque")));
    });
    vi.stubGlobal("fetch", fetchMock);
    renderReview();
    await screen.findByText("第一页");
    fireEvent.click(screen.getByRole("button", { name: "下一页" }));
    expect(await screen.findByText("分页游标已失效，请回到第一页重新读取。")).toBeInTheDocument();
    expect(fetchMock).toHaveBeenCalledTimes(2);
    expect(screen.queryByText("expired cursor raw")).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "回到第一页" }));
    await screen.findByText("第一页");
    expect(fetchMock).toHaveBeenCalledTimes(3);
    expect(reviewRequests(fetchMock).at(-1)?.searchParams.has("cursor")).toBe(false);
  });

  it("分页族前缀失效只让当前页真实刷新一次", async () => {
    const fetchMock = vi.fn(() => Promise.resolve(response(page([review(1)], 1, null))));
    vi.stubGlobal("fetch", fetchMock);
    const { client } = renderReview();
    await screen.findByText("复盘 1");
    expect(fetchMock).toHaveBeenCalledTimes(1);
    await act(async () => { await client.invalidateQueries({ queryKey: ["portfolio", "reviews"] }); });
    await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(2));
  });

  it("total=1000 仅挂 50 卡，Profiler 七样本 P75<50ms 且异常上界<100ms", async () => {
    const fetchMock = vi.fn(() =>
      Promise.resolve(response(page(Array.from({ length: 50 }, (_, i) => review(i + 1)), 1000, "opaque-next"))),
    );
    vi.stubGlobal("fetch", fetchMock);
    await measureReviewMount();
    const samples: number[] = [];
    for (let index = 0; index < 7; index += 1) samples.push(await measureReviewMount());
    const sorted = [...samples].sort((left, right) => left - right);
    const p75 = sorted[Math.ceil(0.75 * samples.length) - 1];
    const maximum = sorted.at(-1) ?? Number.POSITIVE_INFINITY;
    const metrics = `samples=${JSON.stringify(samples)} p75=${p75.toFixed(3)} max=${maximum.toFixed(3)}`;
    process.stdout.write(`[portfolio-review-budget] ${metrics}\n`);
    expect(fetchMock).toHaveBeenCalledTimes(8);
    expect(p75, metrics).toBeLessThan(50);
    expect(maximum, metrics).toBeLessThan(100);
  });
});
