import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { marketBreadthCoverageFixtures } from "@/api/msw/market-fixtures";
import { MarketBreadthContent } from "./MarketBreadth";

describe("MarketBreadthContent", () => {
  it("ok 覆盖态正常展示涨跌停", () => {
    render(<MarketBreadthContent data={marketBreadthCoverageFixtures.ok} />);
    expect(screen.getByText("82")).toBeInTheDocument();
    expect(screen.getByText("7")).toBeInTheDocument();
    expect(screen.queryByText(/统计不完整|覆盖缺失/)).not.toBeInTheDocument();
  });

  it("partial 展示实际计数与覆盖行数且不连坐涨跌平", () => {
    render(<MarketBreadthContent data={marketBreadthCoverageFixtures.partial} />);
    expect(screen.getByText("涨跌停覆盖 2460/4980，统计不完整")).toBeInTheDocument();
    expect(screen.getByText("41")).toBeInTheDocument();
    expect(screen.getByText("3")).toBeInTheDocument();
    expect(screen.getByText("上涨 3120")).toBeInTheDocument();
    expect(screen.getByText("平 180")).toBeInTheDocument();
    expect(screen.getByText("下跌 1680")).toBeInTheDocument();
  });

  it("missing 将涨停跌停显示为破折号且保留涨跌平与总量", () => {
    render(<MarketBreadthContent data={marketBreadthCoverageFixtures.missing} />);
    expect(screen.getByText("涨跌停覆盖缺失，涨停/跌停暂不可用")).toBeInTheDocument();
    expect(screen.getAllByText("—")).toHaveLength(2);
    expect(screen.getByText("上涨 3120")).toBeInTheDocument();
    expect(screen.getByText("下跌 1680")).toBeInTheDocument();
    expect(screen.getByText("4,980")).toBeInTheDocument();
  });
});
