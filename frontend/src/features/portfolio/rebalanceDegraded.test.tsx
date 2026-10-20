import { describe, it, expect, vi, afterEach } from "vitest";
import type { ReactNode } from "react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor } from "@testing-library/react";
import { PortfolioRebalance } from "./PortfolioRebalance";
import { rebalanceSchema } from "@/api/schemas/portfolio";
import { rebalanceFixture, rebalanceDegradedFixture } from "@/api/msw/portfolio-fixtures";

/**
 * FE-CONSUME-056(K-10):AUM 缺失诚实降级——degraded=true 显「数据降级:{reasons}」;
 * ★红线:空 TCA 不得显「成本 0」、不得静默隐藏原因(显式「不可算」占位);其余优化结果照展示。
 */
vi.mock("@tanstack/react-virtual", () => ({
  useVirtualizer: (opts: { count: number; estimateSize: () => number }) => ({
    getTotalSize: () => opts.count * opts.estimateSize(),
    getVirtualItems: () =>
      Array.from({ length: opts.count }, (_, index) => ({
        index,
        key: index,
        size: opts.estimateSize(),
        start: index * opts.estimateSize(),
      })),
    measureElement: () => {},
  }),
}));

function wrapper({ children }: { children: ReactNode }) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return <QueryClientProvider client={qc}>{children}</QueryClientProvider>;
}

function stubRebalance(body: unknown) {
  vi.stubGlobal(
    "fetch",
    vi.fn(async (input: RequestInfo | URL) => {
      const u = String(input instanceof Request ? input.url : input);
      const payload = u.includes("/analytics/portfolio/rebalance") ? body : {};
      return new Response(JSON.stringify(payload), { status: 200, headers: { "Content-Type": "application/json" } });
    }),
  );
}

describe("schema · K-10 additive", () => {
  it("degraded/degrade_reasons 两态 parse;缺键(Phase 前存量响应)nullish 兼容", () => {
    const d = rebalanceSchema.parse(rebalanceDegradedFixture);
    expect(d.degraded).toBe(true);
    expect(d.degrade_reasons).toContain("AUM 不可得");
    expect(d.tca).toEqual([]);
    const ok = rebalanceSchema.parse(rebalanceFixture);
    expect(ok.degraded).toBe(false);
    const legacy = rebalanceSchema.parse({ rows: [], tca: [] }); // 无两键的旧响应
    expect(legacy.degraded).toBeUndefined();
  });
});

describe("PortfolioRebalance · 降级渲染", () => {
  afterEach(() => vi.unstubAllGlobals());

  it("degraded:降级条「数据降级:AUM 不可得 → TCA/容量不可算」;TCA 显『不可算』非成本 0;容量降级文案;优化行照渲", async () => {
    stubRebalance(rebalanceDegradedFixture);
    const { container } = render(<PortfolioRebalance accountId="1" />, { wrapper });
    await waitFor(() => expect(screen.getByText("贵州茅台")).toBeInTheDocument());

    expect(container.textContent).toContain("数据降级:AUM 不可得 → TCA/容量不可算");
    expect(container.textContent).toContain("TCA 不可算:AUM 不可得");
    expect(screen.queryByText("佣金")).toBeNull(); // 空 TCA 不渲 0 值格
    expect(container.textContent).toContain("组合容量不可算:AUM 不可得");
  });

  it("健康态:零降级条,TCA 四格照渲", async () => {
    stubRebalance(rebalanceFixture);
    const { container } = render(<PortfolioRebalance accountId="1" />, { wrapper });
    await waitFor(() => expect(screen.getByText("贵州茅台")).toBeInTheDocument());

    expect(container.textContent).not.toContain("数据降级");
    await waitFor(() => expect(screen.getByText("佣金")).toBeInTheDocument());
    expect(container.textContent).not.toContain("TCA 不可算");
  });
});
