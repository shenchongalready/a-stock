import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { industryFundFlowAmountFixture } from "@/api/msw/market-fixtures";
import { FlowBars } from "./MarketFlowTab";

describe("FlowBars", () => {
  it("main_net_amt=null 显示破折号且不画方向条，真 0 保留", () => {
    render(<FlowBars items={industryFundFlowAmountFixture} />);

    expect(screen.getByLabelText("净额缺失板块净额缺失")).toBeInTheDocument();
    expect(screen.queryByLabelText("净额缺失板块板块净流")).not.toBeInTheDocument();
    expect(screen.getByLabelText("净额为零板块板块净流")).toHaveAttribute("aria-valuenow", "0");
    expect(screen.getByText("0")).toBeInTheDocument();
    expect(screen.getAllByText("—")).toHaveLength(2);
  });
});
