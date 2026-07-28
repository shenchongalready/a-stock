import { beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen } from "@testing-library/react";
import type { ValuationVerdict, ValuationPercentile } from "@/api/schemas/symbol";
import type { FinancialIndicatorRow, FinancialTrends } from "@/api/schemas/financial";
import { valuationVerdictSchema, valuationPercentileSchema } from "@/api/schemas/symbol";
import { financialIndicatorRowSchema, financialTrendsSchema } from "@/api/schemas/financial";
import { financialIndicatorFixture } from "@/api/msw/fixtures";
import { valuationPercentileEmptyFixture, valuationPercentileFixture, valuationVerdictFixture, financialTrendsEmptyFixture, financialTrendsFixture } from "@/api/msw/symbol-fixtures";
import { ValuationTab } from "./ValuationTab";
import { FundamentalTab } from "./FundamentalTab";
import { secondaryEvidenceState } from "./SecondaryEvidenceState";

type QueryStub<T> = {
  data: T | undefined;
  error?: unknown;
  isPending: boolean;
  isError: boolean;
  refetch: ReturnType<typeof vi.fn>;
};

let valuationMain: QueryStub<ValuationVerdict>;
let valuationSide: QueryStub<ValuationPercentile>;
let financialMain: QueryStub<FinancialIndicatorRow[]>;
let financialSide: QueryStub<FinancialTrends>;

vi.mock("@/api/hooks/symbol", () => ({
  useValuationVerdict: () => valuationMain,
  useValuationPercentile: () => valuationSide,
}));
vi.mock("@/api/hooks/stocks", () => ({
  useFinancialIndicators: () => financialMain,
  useFinancialTrends: () => financialSide,
}));
vi.mock("@/api/quote-center", () => ({ useQuote: () => undefined }));

function query<T>(data: T | undefined, state?: Partial<Pick<QueryStub<T>, "isPending" | "isError">>): QueryStub<T> {
  return { data, isPending: false, isError: false, refetch: vi.fn(), ...state };
}

beforeEach(() => {
  valuationMain = query(valuationVerdictSchema.parse(valuationVerdictFixture));
  valuationSide = query(valuationPercentileSchema.parse(valuationPercentileFixture));
  financialMain = query([financialIndicatorRowSchema.parse(financialIndicatorFixture)]);
  financialSide = query(financialTrendsSchema.parse(financialTrendsFixture));
});

describe("FE-AUDIT-008B · 副证据诚实分层", () => {
  it("状态判定钉死 pending/error/stale/empty/ready 五态", () => {
    expect(secondaryEvidenceState({ isPending: true, isError: false, hasUsableData: false })).toBe("loading");
    expect(secondaryEvidenceState({ isPending: false, isError: true, hasUsableData: false })).toBe("error");
    expect(secondaryEvidenceState({ isPending: false, isError: true, hasUsableData: true })).toBe("stale");
    expect(secondaryEvidenceState({ isPending: false, isError: false, hasUsableData: false })).toBe("empty");
    expect(secondaryEvidenceState({ isPending: false, isError: false, hasUsableData: true })).toBe("ready");
  });

  it("估值副查询 pending 时主估值保留并显示部分可用", () => {
    valuationSide = query<ValuationPercentile>(undefined, { isPending: true });
    render(<ValuationTab code="600519.SH" />);
    expect(screen.getByText("PE-TTM")).toBeInTheDocument();
    expect(screen.getByText("部分可用 · 估值分位加载中")).toBeInTheDocument();
  });

  it("估值副查询失败仅重试副端点，主证据不消失", () => {
    valuationSide = query<ValuationPercentile>(undefined, { isError: true });
    render(<ValuationTab code="600519.SH" />);
    expect(screen.getByText("部分可用 · 估值分位读取失败")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "重试估值分位" }));
    expect(valuationSide.refetch).toHaveBeenCalledTimes(1);
    expect(valuationMain.refetch).not.toHaveBeenCalled();
  });

  it("估值成功真空显明确空态且彻底删除‘待后端’", () => {
    valuationSide = query(valuationPercentileSchema.parse(valuationPercentileEmptyFixture));
    render(<ValuationTab code="600519.SH" />);
    expect(screen.getByText("暂无估值分位数据")).toBeInTheDocument();
    expect(screen.queryByText(/待后端/)).not.toBeInTheDocument();
  });

  it("估值缓存刷新失败继续显示旧分位并标可能滞后", () => {
    valuationSide = query(valuationPercentileSchema.parse(valuationPercentileFixture), { isError: true });
    render(<ValuationTab code="600519.SH" />);
    expect(screen.getByText("可能滞后 · 估值分位刷新失败，显示上次数据")).toBeInTheDocument();
    expect(screen.getByTitle("78")).toBeInTheDocument();
  });

  it("趋势副查询 pending 时财务主数据保留并显示部分可用", () => {
    financialSide = query<FinancialTrends>(undefined, { isPending: true });
    render(<FundamentalTab code="600519.SH" />);
    expect(screen.getByText("ROE")).toBeInTheDocument();
    expect(screen.getByText("部分可用 · 财务趋势加载中")).toBeInTheDocument();
  });

  it("趋势副查询失败仅重试副端点，主证据不消失", () => {
    financialSide = query<FinancialTrends>(undefined, { isError: true });
    render(<FundamentalTab code="600519.SH" />);
    expect(screen.getByText("部分可用 · 财务趋势读取失败")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "重试财务趋势" }));
    expect(financialSide.refetch).toHaveBeenCalledTimes(1);
    expect(financialMain.refetch).not.toHaveBeenCalled();
  });

  it("趋势成功真空显明确空态", () => {
    financialSide = query(financialTrendsSchema.parse(financialTrendsEmptyFixture));
    render(<FundamentalTab code="600519.SH" />);
    expect(screen.getByText("暂无财务趋势数据")).toBeInTheDocument();
  });

  it("趋势缓存刷新失败继续显示旧同比并标可能滞后", () => {
    financialSide = query(financialTrendsSchema.parse(financialTrendsFixture), { isError: true });
    render(<FundamentalTab code="600519.SH" />);
    expect(screen.getByText("可能滞后 · 财务趋势刷新失败，显示上次数据")).toBeInTheDocument();
    expect(screen.getAllByText("同比").length).toBeGreaterThan(0);
  });
});
