import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen } from "@testing-library/react";
import { MemoryRouter, useLocation } from "react-router-dom";
import { describe, expect, it, vi } from "vitest";
import { usePortfolioReviews } from "@/api/hooks/portfolio";
import type { ReviewRow } from "@/api/schemas/portfolio";
import { PortfolioReview } from "./PortfolioReview";

vi.mock("@/api/hooks/portfolio", () => ({ usePortfolioReviews: vi.fn(), PORTFOLIO_REVIEW_PAGE_SIZE: 50 }));

const reviews: ReviewRow[] = [
  { id: 1, ts_code: "600519.SH", stock_name: "贵州茅台", direction: "加仓", reason: "趋势确认" },
  { id: 2, ts_code: "000001.SZ", stock_name: "平安银行", side: "减仓", reason: "控制暴露" },
];

function LocationProbe() {
  return <output aria-label="当前地址">{useLocation().pathname}</output>;
}

function renderReview() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  vi.mocked(usePortfolioReviews).mockReturnValue({
    data: { items: reviews, total: 2, limit: 50, has_more: false, next_cursor: null },
    error: null,
    isPending: false,
    isError: false,
    isFetching: false,
    refetch: vi.fn(),
  } as unknown as ReturnType<typeof usePortfolioReviews>);

  return render(
    <MemoryRouter initialEntries={["/portfolio?account=account-1"]}>
      <QueryClientProvider client={client}>
        <LocationProbe />
        <PortfolioReview accountId="account-1" />
      </QueryClientProvider>
    </MemoryRouter>,
  );
}

describe("PortfolioReview · 方向语义色与本行导航", () => {
  it("加仓命中 bull、减仓命中 bear，点击分别进入自身标的", () => {
    renderReview();

    expect(usePortfolioReviews).toHaveBeenCalledWith("account-1", null);

    const addBadge = screen.getByText("加仓");
    const reduceBadge = screen.getByText("减仓");
    expect(addBadge).toHaveClass("text-bull-text", "bg-error-surface");
    expect(addBadge).not.toHaveClass("text-bear-text");
    expect(reduceBadge).toHaveClass("text-bear-text");
    expect(reduceBadge).not.toHaveClass("text-bull-text");

    fireEvent.click(addBadge.closest("button")!);
    expect(screen.getByLabelText("当前地址")).toHaveTextContent("/s/600519.SH");

    fireEvent.click(reduceBadge.closest("button")!);
    expect(screen.getByLabelText("当前地址")).toHaveTextContent("/s/000001.SZ");
  });
});
