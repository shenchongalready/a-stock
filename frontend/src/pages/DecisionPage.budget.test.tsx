import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { QuoteProvider } from "@/api/quote-center";
import DecisionPage from "./DecisionPage";

vi.mock("@/features/decision/DecisionShadow", () => ({ DecisionShadow: () => <div>影子账户范围外占位</div> }));

const observed = new Map<Element, MockIntersectionObserver>();
const observerMargins: string[] = [];

class MockIntersectionObserver implements IntersectionObserver {
  readonly root = null;
  readonly rootMargin: string;
  readonly thresholds = [0];
  constructor(private readonly callback: IntersectionObserverCallback, options?: IntersectionObserverInit) {
    this.rootMargin = options?.rootMargin ?? "";
    observerMargins.push(this.rootMargin);
  }
  observe(target: Element) { observed.set(target, this); }
  unobserve(target: Element) { observed.delete(target); }
  disconnect() {
    for (const [target, owner] of observed) if (owner === this) observed.delete(target);
  }
  takeRecords(): IntersectionObserverEntry[] { return []; }
  enter(target: Element) {
    const rect = target.getBoundingClientRect();
    this.callback(
      [{ target, isIntersecting: true, intersectionRatio: 1, time: 0, boundingClientRect: rect, intersectionRect: rect, rootBounds: null }],
      this,
    );
  }
}

const plan = {
  id: 1,
  ts_code: "600519.SH",
  stock_name: "贵州茅台",
  direction: "BUY",
  status: "DRAFT",
  plan_price: 1680,
  take_profit_price: 1850,
  stop_loss_price: 1600,
  position_pct: 0.08,
  confidence: 0.72,
  citations: [],
};
const realtimePath = ["", "quote", "realtime"].join("/");

function responseFor(url: string): unknown {
  const parsed = new URL(url);
  if (parsed.pathname.endsWith("/trade-plans")) return { rows: [plan], total: 1, limit: 50, offset: 0 };
  if (parsed.pathname.endsWith("/decision-journal")) return { summary: { total_plans: 1, total_realized_pnl: null }, by_symbol: [], recent: [] };
  if (parsed.pathname.endsWith("/alert-rules")) return { rows: [], total: 0, limit: 50, offset: 0, price_basis: "INTRADAY_1M" };
  if (parsed.pathname.endsWith(realtimePath)) return [];
  if (parsed.pathname.endsWith("/investment-accounts")) return [{ id: 1, account_name: "主账户", is_default: true }];
  if (parsed.pathname.endsWith("/tasks")) return [];
  throw new Error(`unexpected request:${url}`);
}

function renderPage(initialEntry = "/decision") {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } });
  return render(
    <MemoryRouter initialEntries={[initialEntry]}>
      <QueryClientProvider client={queryClient}>
        <QuoteProvider><DecisionPage /></QuoteProvider>
      </QueryClientProvider>
    </MemoryRouter>,
  );
}

function enterBias() {
  const target = document.querySelector("#sec-bias [data-lazy-mount]");
  if (!target) throw new Error("missing bias lazy target");
  const observer = observed.get(target);
  if (!observer) throw new Error("missing bias observer");
  act(() => observer.enter(target));
  return target;
}

describe("DecisionPage · FE-AUDIT-009A 冷启动请求预算", () => {
  const requests: string[] = [];

  beforeEach(() => {
    requests.length = 0;
    observed.clear();
    observerMargins.length = 0;
    vi.stubGlobal("IntersectionObserver", MockIntersectionObserver);
    Object.defineProperty(Element.prototype, "scrollIntoView", { configurable: true, value: vi.fn() });
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input instanceof Request ? input.url : input);
      requests.push(url);
      return new Response(JSON.stringify(responseFor(url)), { status: 200, headers: { "Content-Type": "application/json" } });
    }));
  });

  afterEach(() => {
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
  });

  it("冷 /decision 仅 4 条业务 GET；Bias 未进视口时账户/tasks 均为 0", async () => {
    renderPage();
    await waitFor(() => expect(requests.some((url) => new URL(url).pathname.endsWith(realtimePath))).toBe(true));

    const paths = requests.map((url) => new URL(url).pathname);
    expect(paths).toHaveLength(4);
    expect(new Set(paths)).toEqual(new Set([
      "/api/trade-plans",
      "/api/decision-journal",
      "/api/alert-rules",
      `/api${realtimePath}`,
    ]));
    expect(paths.some((path) => path.endsWith("/investment-accounts"))).toBe(false);
    expect(paths.some((path) => path.endsWith("/tasks"))).toBe(false);
    expect(observerMargins).toEqual(["0px"]);
    expect(screen.getByLabelText("行为偏差等待进入视口")).toBeInTheDocument();
    expect(document.getElementById("sec-bias")).toHaveClass("min-h-[360px]");
  });

  it("StageNav/hash 均命中稳定 sec-bias；进入后账户一次、历史只发 scoped limit=20 一次", async () => {
    renderPage("/decision#sec-bias");
    const section = document.getElementById("sec-bias");
    expect(section?.scrollIntoView).toHaveBeenCalledWith({ block: "start" });

    fireEvent.click(screen.getByRole("button", { name: /④.*行为偏差/ }));
    expect(section?.scrollIntoView).toHaveBeenCalledWith({ behavior: "smooth", block: "start" });

    const target = enterBias();
    await waitFor(() => {
      const paths = requests.map((url) => new URL(url).pathname);
      expect(paths.filter((path) => path.endsWith("/investment-accounts"))).toHaveLength(1);
      expect(paths.filter((path) => path.endsWith("/tasks"))).toHaveLength(1);
    });
    expect(target).toHaveAttribute("data-lazy-state", "mounted");
    const taskRequest = requests.find((url) => new URL(url).pathname.endsWith("/tasks"));
    expect(taskRequest).toBeDefined();
    const params = new URL(taskRequest!).searchParams;
    expect(Array.from(params.entries())).toEqual([
      ["task_type", "trade_journal.analyze"],
      ["limit", "20"],
    ]);

    await new Promise((resolve) => setTimeout(resolve, 0));
    expect(observed.has(target)).toBe(false);
    const paths = requests.map((url) => new URL(url).pathname);
    expect(paths.filter((path) => path.endsWith("/investment-accounts"))).toHaveLength(1);
    expect(paths.filter((path) => path.endsWith("/tasks"))).toHaveLength(1);
  });
});
