import { describe, it, expect, vi, afterEach } from "vitest";
import type { ReactNode } from "react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor } from "@testing-library/react";
import { PortfolioRisk } from "./PortfolioRisk";
import { PortfolioValuation } from "./PortfolioValuation";
import { riskSnapshotSchema, portfolioValuationPercentileSchema, industryExposureSchema } from "@/api/schemas/portfolio";
import { riskSnapshotFixture, industryExposureFixture } from "@/api/msw/portfolio-fixtures";
import { portfolioValuationFixture } from "@/api/msw/fixtures";
import { portfolioValuationPercentileFixture } from "@/api/msw/today-fixtures";

/**
 * FE-F2-PORTFOLIO-TRUTH(FUNC-AUDIT-002 车A):三面真形——
 * ①风险:factor {factor,label,weighted_score,coverage_weight}·summary.risk_drivers·仪表=研判置信度(无独立风险分);
 * ②估值分位:真键 portfolio_percentiles·0-1 → 显 %;③行业:weight 0-1 → 真 30% 显 30%·臆造 benchmark/active 已删。
 */
function wrapper({ children }: { children: ReactNode }) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return <QueryClientProvider client={qc}>{children}</QueryClientProvider>;
}

function stubFetch() {
  vi.stubGlobal(
    "fetch",
    vi.fn(async (input: RequestInfo | URL) => {
      const u = String(input instanceof Request ? input.url : input);
      let body: unknown = {};
      if (u.includes("/analytics/portfolio/risk-snapshot")) body = riskSnapshotFixture;
      else if (u.includes("/analytics/portfolio/risk-exposure")) body = { industry_exposure: industryExposureFixture };
      else if (u.includes("/analytics/portfolio/valuation-percentile")) body = portfolioValuationPercentileFixture;
      else if (u.includes("/analytics/portfolio/valuation")) body = portfolioValuationFixture;
      return new Response(JSON.stringify(body), { status: 200, headers: { "Content-Type": "application/json" } });
    }),
  );
}

describe("schema 真形 parse(fixture 镜像自洽)", () => {
  it("risk-snapshot:summary.risk_drivers 3 条·factor 真四键·liquidity weighted_score=null 合法", () => {
    const r = riskSnapshotSchema.parse(riskSnapshotFixture);
    expect(r.summary?.risk_drivers).toHaveLength(3);
    expect(r.summary?.risk_level).toBe("MEDIUM");
    expect(r.risk_exposure?.factor_exposure[0]).toMatchObject({ factor: "valuation", label: "估值", weighted_score: 62.4, coverage_weight: 0.92 });
    expect(r.risk_exposure?.factor_exposure.find((f) => f.factor === "liquidity")?.weighted_score).toBeNull();
  });

  it("估值分位:真键 portfolio_percentiles·0-1;行业:0-1 权重·fixture 无臆造 benchmark_weight/active 键", () => {
    const v = portfolioValuationPercentileSchema.parse(portfolioValuationPercentileFixture);
    expect(v.portfolio_percentiles?.pe_ttm).toBe(0.42);
    const row = industryExposureSchema.parse(industryExposureFixture[0]);
    expect(row.weight).toBe(0.308);
    expect("benchmark_weight" in industryExposureFixture[0]).toBe(false);
    expect("active" in industryExposureFixture[0]).toBe(false);
  });
});

describe("PortfolioRisk · 仪表=研判置信度·drivers·因子真形", () => {
  afterEach(() => vi.unstubAllGlobals());

  it("仪表标「研判置信度」(禁冒充风险分)+ 风险等级徽标 + drivers 上屏 + 因子中文 label/覆盖%·null 显 —", async () => {
    stubFetch();
    render(<PortfolioRisk />, { wrapper });
    await waitFor(() => expect(screen.getByText("研判置信度")).toBeInTheDocument(), { timeout: 3000 });
    expect(screen.getByText("风险等级 MEDIUM")).toBeInTheDocument();
    expect(screen.getByText(/top1 权重 31%/)).toBeInTheDocument();
    expect(screen.getByText("估值")).toBeInTheDocument();
    expect(screen.getByText("62.4")).toBeInTheDocument();
    // 臆造口径已删:无 CNE5/相对基准字样、无旧 items 渲染。
    expect(screen.queryByText(/CNE5/)).toBeNull();
    expect(screen.queryByText(/相对基准/)).toBeNull();
  });
});

describe("PortfolioValuation · 分位 0-1 显 % · 行业 0-1 显真百分比 · 臆造主动列已删", () => {
  afterEach(() => vi.unstubAllGlobals());

  it("PE 分位 0.42 → 42%;行业 0.308 → 30.8%(非 0.3%);无「主动」列", async () => {
    stubFetch();
    render(<PortfolioValuation accountId="1" />, { wrapper });
    await waitFor(() => expect(screen.getByText("42%")).toBeInTheDocument(), { timeout: 3000 });
    expect(screen.getByText("30.8%")).toBeInTheDocument();
    expect(screen.queryByText("0.3%")).toBeNull();
    expect(screen.queryByText(/主动/)).toBeNull();
  });
});
