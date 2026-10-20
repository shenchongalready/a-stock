import { MemoryRouter } from "react-router-dom";
import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { SymbolHeader } from "./SymbolHeader";
import { SymbolVerdict } from "./SymbolVerdict";

const analyzeMutate = vi.fn();
const emptyQuery = { data: [] as unknown[], error: null, isPending: false, isError: false, isFetching: false, refetch: vi.fn() };

vi.mock("@/api/hooks/symbol", () => ({
  useAnalyzeStock: () => ({ isPending: false, mutate: analyzeMutate, conflict: null, failureMessage: "服务端明确失败：风险模型缺失" }),
  useRiskScore: () => ({ data: undefined }),
  useValuationVerdict: () => ({ data: undefined }),
  useStockInfo: () => ({ data: undefined }),
  useValuationPercentile: () => ({ data: undefined }),
  useStockReports: () => emptyQuery,
}));
vi.mock("@/api/hooks/reports", () => ({ useReportDetail: () => ({ ...emptyQuery, data: undefined }) }));
vi.mock("@/api/quote-center", () => ({ useQuote: () => undefined }));
vi.mock("@/api/hooks/watchlist", () => ({ useStageByCode: () => new Map() }));
vi.mock("./SymbolFollowButton", () => ({ SymbolFollowButton: () => null }));

describe("Symbol analysis failure surfaces", () => {
  it("Header 显示真实摘要且重新分析按钮已解锁", () => {
    render(<MemoryRouter><SymbolHeader code="600519.SH" /></MemoryRouter>);
    expect(screen.getByRole("alert")).toHaveTextContent("服务端明确失败：风险模型缺失");
    const button = screen.getByRole("button", { name: /重新分析/ });
    expect(button).toBeEnabled();
    fireEvent.click(button);
    expect(analyzeMutate).toHaveBeenCalledTimes(1);
  });

  it("Verdict 空态发起面显示真实摘要且按钮已解锁", () => {
    render(<MemoryRouter><SymbolVerdict code="600519.SH" /></MemoryRouter>);
    expect(screen.getByRole("alert")).toHaveTextContent("服务端明确失败：风险模型缺失");
    expect(screen.getByRole("button", { name: "重新分析" })).toBeEnabled();
  });
});
