import { describe, it, expect, vi, afterEach } from "vitest";
import type { ReactNode } from "react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor } from "@testing-library/react";
import { industryComparisonFixture } from "@/api/msw/symbol-fixtures";
import { PeerTab } from "./PeerTab";

/**
 * CT-02 渲染无变证据:用现有 industry-comparison fixture 渲 PeerTab,
 * 断言 comparison 四行的 target/行业均/排名读数——去 as-cast 前先绿(基线)、去后仍绿 = 渲染无变。
 */
function wrapper({ children }: { children: ReactNode }) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return <QueryClientProvider client={qc}>{children}</QueryClientProvider>;
}

describe("PeerTab · comparison 渲染(CT-02 fixture 基线)", () => {
  afterEach(() => vi.unstubAllGlobals());

  it("fixture 四指标行:target/行业均按 zod 值渲出,排名 ratio×100", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async () => new Response(JSON.stringify(industryComparisonFixture), { status: 200, headers: { "Content-Type": "application/json" } })),
    );
    render(<PeerTab code="600519.SH" />, { wrapper });
    await waitFor(() => expect(screen.getByText("PE-TTM")).toBeInTheDocument());

    // PE-TTM target 28.4 / PB target 9.6 / 股息率 pct 渲 %;排名 rank_pct 0.62→62%
    expect(screen.getByText("28.4")).toBeInTheDocument();
    expect(screen.getByText("9.6")).toBeInTheDocument();
    expect(screen.getByText("24.1")).toBeInTheDocument(); // PE 行业均
    expect(screen.getByText(/\+?62%/)).toBeInTheDocument();
    // 可比公司面板渲出(Pane 标题 + 列头,≥2 处)
    expect(screen.getAllByText("可比公司").length).toBeGreaterThan(0);
  });
});
