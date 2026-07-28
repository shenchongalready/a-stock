import { act, render, screen, waitFor, renderHook } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { ReactNode } from "react";
import LabPage from "./LabPage";
import { LazyMount } from "@/components/data/LazyMount";
import { useReportReadinessScan } from "@/api/hooks/readiness";

/**
 * FE-PERF-LAB-LAZY(车A)回归门:①首屏只挂 StageNav+研报库(7 区零请求探针);
 * ②锚点跳转(hash)scrollIntoView → 占位进视口 → observer 触发 mount;
 * ③readiness scan 失败仅一次(retry:false·500 重试=再触发 6.5s 重计算)。
 */
const probes = vi.hoisted(() => ({ first: [] as string[], lazy: [] as string[] }));

vi.mock("@/features/lab/LabStageNav", () => ({ LabStageNav: () => { probes.first.push("nav"); return <div>nav</div>; } }));
vi.mock("@/features/lab/LabLibrary", () => ({ LabLibrary: () => { probes.first.push("library"); return <div>library</div>; } }));
vi.mock("@/features/lab/LabRecs", () => ({ LabRecs: () => { probes.lazy.push("recs"); return <div>recs</div>; } }));
vi.mock("@/features/lab/LabRuns", () => ({ LabRuns: () => { probes.lazy.push("runs"); return <div>runs</div>; } }));
vi.mock("@/features/lab/LabConclusions", () => ({ LabConclusions: () => { probes.lazy.push("conclusions"); return <div>conclusions</div>; } }));
vi.mock("@/features/lab/LabReadiness", () => ({ LabReadiness: () => { probes.lazy.push("readiness"); return <div>readiness</div>; } }));
vi.mock("@/features/lab/LabFactors", () => ({ LabFactors: () => { probes.lazy.push("factors"); return <div>factors</div>; } }));
vi.mock("@/features/lab/LabBacktest", () => ({ LabBacktest: () => { probes.lazy.push("backtest"); return <div>backtest</div>; } }));
vi.mock("@/features/lab/LabRegime", () => ({ LabRegime: () => { probes.lazy.push("regime"); return <div>regime</div>; } }));

const observed = new Map<Element, MockIntersectionObserver>();
// rootMargin 微车:捕获每个 observer 的构造 options,断言 LabPage 关预取(0px)/LazyMount 默认(400px)。
const capturedMargins: (string | undefined)[] = [];

class MockIntersectionObserver implements IntersectionObserver {
  readonly root = null;
  readonly rootMargin: string;
  readonly thresholds = [0];
  constructor(private readonly callback: IntersectionObserverCallback, options?: IntersectionObserverInit) {
    this.rootMargin = options?.rootMargin ?? "";
    capturedMargins.push(options?.rootMargin);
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

function enterLazy(label: string) {
  const placeholder = screen.getByLabelText(`${label}等待进入视口`);
  const target = placeholder.closest("[data-lazy-mount]");
  if (!target) throw new Error(`missing lazy target:${label}`);
  const observer = observed.get(target);
  if (!observer) throw new Error(`missing observer:${label}`);
  act(() => observer.enter(target));
  return target;
}

function renderPage(initialEntry = "/lab") {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={queryClient}>
      <MemoryRouter initialEntries={[initialEntry]}>
        <LabPage />
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

describe("LabPage 8 区视口懒挂载", () => {
  beforeEach(() => {
    probes.first.length = 0;
    probes.lazy.length = 0;
    observed.clear();
    capturedMargins.length = 0;
    vi.stubGlobal("IntersectionObserver", MockIntersectionObserver);
    Element.prototype.scrollIntoView = vi.fn();
  });

  afterEach(() => vi.unstubAllGlobals());

  it("首屏只挂 StageNav+研报库;7 区占位零探针,逐块进入独立挂载", async () => {
    renderPage();
    expect(new Set(probes.first)).toEqual(new Set(["nav", "library"]));
    expect(probes.lazy).toEqual([]);

    const pairs: [string, string][] = [
      ["建议追踪", "recs"],
      ["研究运行", "runs"],
      ["研究结论", "conclusions"],
      ["报告就绪", "readiness"],
      ["因子 Zoo", "factors"],
      ["回测验证", "backtest"],
      ["市场状态", "regime"],
    ];
    for (const [label, probe] of pairs) {
      const target = enterLazy(label);
      await waitFor(() => expect(probes.lazy).toContain(probe));
      expect(target).toHaveAttribute("data-lazy-state", "mounted");
    }
  });

  it("锚点跳转(/lab#sec-factors):scrollIntoView 命中因子区 → 占位进视口 → mount", async () => {
    renderPage("/lab#sec-factors");
    // hash effect 已对目标 section 调 scrollIntoView(真实浏览器由此把占位滚进视口)。
    expect(Element.prototype.scrollIntoView).toHaveBeenCalled();
    expect(probes.lazy).toEqual([]); // 滚动前未挂
    enterLazy("因子 Zoo"); // 模拟占位随滚动进入视口
    await waitFor(() => expect(probes.lazy).toContain("factors"));
  });

  // rootMargin 微车:LabPage 关 400px 预取(砍首屏预算优先);jsdom 无真几何,
  // 首屏门的最终裁决=真环境 /lab 首屏请求 ≤3(登真核班车)。
  it("LabPage 7 区 observer 全 rootMargin=0px(关预取);LazyMount 不传参默认 400px 0px(Today/Ops 滚动预取保持)", () => {
    renderPage();
    expect(capturedMargins).toHaveLength(7);
    expect(new Set(capturedMargins)).toEqual(new Set(["0px"]));

    capturedMargins.length = 0;
    render(<LazyMount label="默认预取"><div>x</div></LazyMount>);
    expect(capturedMargins).toEqual(["400px 0px"]);
  });
});

describe("useReportReadinessScan · 重计算 GET 零自动重试", () => {
  afterEach(() => vi.unstubAllGlobals());

  it("500 失败仅一次请求(hook 自带 retry:false·不吃全局重试)", async () => {
    let calls = 0;
    vi.stubGlobal(
      "fetch",
      vi.fn(async () => {
        calls += 1;
        return new Response(JSON.stringify({ detail: "recompute failed" }), { status: 500, headers: { "Content-Type": "application/json" } });
      }),
    );
    // wrapper 不设 retry:false(还原全局默认),证 hook 自身 retry:false 生效。
    const qc = new QueryClient();
    const wrapper = ({ children }: { children: ReactNode }) => <QueryClientProvider client={qc}>{children}</QueryClientProvider>;
    const { result } = renderHook(() => useReportReadinessScan(), { wrapper });
    await waitFor(() => expect(result.current.isError).toBe(true), { timeout: 5000 });
    expect(calls).toBe(1);
  });
});
