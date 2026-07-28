import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { dataSyncCoverageFixture, dataSyncStrategyFixture } from "@/api/msw/ops-fixtures";
import OpsPage from "./OpsPage";

vi.mock("@/app/auth", () => ({ useAuth: () => ({ role: "ADMIN" }) }));

const observed = new Map<Element, MockIntersectionObserver>();
const observerOptions: IntersectionObserverInit[] = [];

class MockIntersectionObserver implements IntersectionObserver {
  readonly root: Element | Document | null;
  readonly rootMargin: string;
  readonly thresholds: readonly number[];
  constructor(private readonly callback: IntersectionObserverCallback, options: IntersectionObserverInit = {}) {
    observerOptions.push(options);
    this.root = options.root ?? null;
    this.rootMargin = options.rootMargin ?? "0px";
    this.thresholds = Array.isArray(options.threshold) ? options.threshold : [options.threshold ?? 0];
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

function enterSection(id: string) {
  const target = document.querySelector(`#${id} [data-lazy-mount]`);
  if (!target) throw new Error(`missing lazy target:${id}`);
  const observer = observed.get(target);
  if (!observer) throw new Error(`missing observer:${id}`);
  act(() => observer.enter(target));
  return target;
}

function renderPage() {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } });
  return render(
    <QueryClientProvider client={queryClient}>
      <OpsPage />
    </QueryClientProvider>,
  );
}

describe("OpsPage · FE-CONSUME-050 lazy sections", () => {
  const requests: string[] = [];

  beforeEach(() => {
    requests.length = 0;
    observed.clear();
    observerOptions.length = 0;
    vi.stubGlobal("IntersectionObserver", MockIntersectionObserver);
    Object.defineProperty(HTMLElement.prototype, "scrollIntoView", { configurable: true, value: vi.fn() });
    vi.stubGlobal(
      "fetch",
      vi.fn(async (input: RequestInfo | URL) => {
        const path = new URL(String(input instanceof Request ? input.url : input)).pathname;
        requests.push(path);
        const body = path.endsWith("/data-sync/strategy")
          ? dataSyncStrategyFixture
          : path.endsWith("/data-sync/coverage-snapshot")
            ? dataSyncCoverageFixture
            : path.endsWith("/admin/ops/dashboard") || path.endsWith("/admin/data-sources/health")
              ? {}
              : [];
        return new Response(JSON.stringify(body), { status: 200, headers: { "Content-Type": "application/json" } });
      }),
    );
  });

  afterEach(() => {
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
  });

  it("首屏只发 health 两读;同步区未进视口不发,进视口后才发两读", async () => {
    renderPage();
    expect(observerOptions).toHaveLength(7);
    expect(observerOptions.map((options) => options.rootMargin)).toEqual(Array(7).fill("0px"));
    await waitFor(() => expect(requests).toHaveLength(2));
    expect(new Set(requests)).toEqual(new Set(["/api/admin/ops/dashboard", "/api/admin/data-sources/health"]));
    expect(screen.getByLabelText("数据同步等待进入视口")).toBeInTheDocument();
    expect(requests.some((path) => path.includes("/data-sync/strategy"))).toBe(false);

    const target = enterSection("sec-sync");
    await waitFor(() => expect(requests).toContain("/api/admin/data-sync/strategy"));
    expect(requests).toContain("/api/admin/data-sync/coverage-snapshot");
    expect(target).toHaveAttribute("data-lazy-state", "mounted");
    expect(requests.some((path) => path.includes("/scheduler/"))).toBe(false);
  });

  it("点击 StageNav ⑥审计滚到稳定锚点,进入视口后 mount 并发审计两读", async () => {
    renderPage();
    await waitFor(() => expect(requests).toHaveLength(2));
    const auditSection = document.getElementById("sec-audit");
    fireEvent.click(screen.getByRole("button", { name: /⑥.*审计/ }));
    expect(auditSection?.scrollIntoView).toHaveBeenCalledWith({ behavior: "smooth", block: "start" });

    const target = enterSection("sec-audit");
    await waitFor(() => expect(requests).toContain("/api/admin/audit-logs"));
    expect(requests).toContain("/api/llm/calls");
    expect(target).toHaveAttribute("data-lazy-state", "mounted");
  });
});
