import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import TodayPage from "./TodayPage";

const probes = vi.hoisted(() => ({ first: [] as string[], lazy: [] as string[] }));

vi.mock("@/features/today/CommandStrip", () => ({ CommandStrip: () => { probes.first.push("command"); return <div>command</div>; } }));
vi.mock("@/features/today/TodayTodo", () => ({ TodayTodo: () => { probes.first.push("todo"); return <div>todo</div>; } }));
vi.mock("@/features/today/WatchTable", () => ({ WatchTable: () => { probes.first.push("watch"); return <div>watch</div>; } }));
vi.mock("@/features/today/PremarketBrief", () => ({ PremarketBrief: () => { probes.first.push("brief"); return <div>brief</div>; } }));
vi.mock("@/features/today/SectorHeatmap", () => ({ SectorHeatmap: () => { probes.lazy.push("sector"); return <div>sector</div>; } }));
vi.mock("@/features/today/TodayPriority", () => ({ TodayPriority: () => { probes.lazy.push("priority"); return <div>priority</div>; } }));
vi.mock("@/features/today/PriorityDecisions", () => ({ PriorityDecisions: () => { probes.lazy.push("decisions"); return <div>decisions</div>; } }));
vi.mock("@/features/today/MarketBreadth", () => ({ MarketBreadth: () => { probes.lazy.push("breadth"); return <div>breadth</div>; } }));
vi.mock("@/features/today/HoldingsNews", () => ({ HoldingsNews: () => { probes.lazy.push("holdings-news"); return <div>holdings news</div>; } }));
vi.mock("@/features/today/RecentReports", () => ({ RecentReports: () => { probes.lazy.push("reports"); return <div>reports</div>; } }));
vi.mock("@/features/today/MarketTape", () => ({ MarketTape: () => { probes.lazy.push("market-news"); return <div>market news</div>; } }));

const observed = new Map<Element, MockIntersectionObserver>();

class MockIntersectionObserver implements IntersectionObserver {
  readonly root = null;
  readonly rootMargin = "0px";
  readonly thresholds = [0];
  constructor(private readonly callback: IntersectionObserverCallback) {}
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

function enterLazy(label: string) {
  const placeholder = screen.getByLabelText(`${label}等待进入视口`);
  const target = placeholder.closest("[data-lazy-mount]");
  if (!target) throw new Error(`missing lazy target:${label}`);
  const observer = observed.get(target);
  if (!observer) throw new Error(`missing observer:${label}`);
  act(() => observer.enter(target));
  return target;
}

function renderPage() {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const view = render(
    <QueryClientProvider client={queryClient}>
      <MemoryRouter>
        <TodayPage />
      </MemoryRouter>
    </QueryClientProvider>,
  );
  return { ...view, queryClient };
}

describe("TodayPage 非首屏数据懒挂载", () => {
  beforeEach(() => {
    probes.first.length = 0;
    probes.lazy.length = 0;
    observed.clear();
    vi.stubGlobal("IntersectionObserver", MockIntersectionObserver);
  });

  afterEach(() => vi.unstubAllGlobals());

  it("首屏模块立即挂载；非首屏未进视口零请求探针，逐块进入后独立挂载", async () => {
    renderPage();
    expect(new Set(probes.first)).toEqual(new Set(["command", "todo", "watch", "brief"]));
    expect(probes.lazy).toEqual([]);
    expect(screen.getByText("brief")).toBeInTheDocument();

    const sector = enterLazy("行业资金热力");
    await waitFor(() => expect(probes.lazy).toEqual(["sector"]));
    expect(sector).toHaveAttribute("data-lazy-state", "mounted");
    expect(screen.getByLabelText("持仓新闻等待进入视口")).toBeInTheDocument();

    const remaining: [string, string][] = [
      ["今日优先级", "priority"],
      ["优先决策", "decisions"],
      ["市场宽度", "breadth"],
      ["持仓新闻", "holdings-news"],
      ["近期研报", "reports"],
      ["市场快讯", "market-news"],
    ];
    for (const [label, probe] of remaining) {
      enterLazy(label);
      await waitFor(() => expect(probes.lazy).toContain(probe));
    }
    expect(new Set(probes.lazy)).toEqual(new Set(["sector", ...remaining.map(([, probe]) => probe)]));
  });

  it("刷新按钮只提交带 predicate 的靶向失效", () => {
    const { queryClient } = renderPage();
    const invalidate = vi.spyOn(queryClient, "invalidateQueries");
    fireEvent.click(screen.getByRole("button", { name: "刷新" }));
    expect(invalidate).toHaveBeenCalledOnce();
    expect(invalidate.mock.calls[0]?.[0]).toEqual({ predicate: expect.any(Function) });
  });
});
