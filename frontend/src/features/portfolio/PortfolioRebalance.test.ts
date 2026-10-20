import { describe, expect, it } from "vitest";
import {
  rebalanceMissingLiquidityFixture,
  rebalanceMissingRiskModelFixture,
  rebalanceTurnoverBoundFixture,
} from "@/api/msw/portfolio-fixtures";
import { REBALANCE_UNAVAILABLE_KIND, rebalanceUnavailableCopy } from "./PortfolioRebalance";

describe("PortfolioRebalance · 不可用真因分型", () => {
  it.each([
    [rebalanceMissingRiskModelFixture, REBALANCE_UNAVAILABLE_KIND.RISK_MODEL, "缺少风险模型数据"],
    [rebalanceMissingLiquidityFixture, REBALANCE_UNAVAILABLE_KIND.LIQUIDITY, "缺少流动性数据"],
  ])("%s 透传后端 detail，且不诱导放宽换手约束", (fixture, kind, title) => {
    const copy = rebalanceUnavailableCopy(fixture.note);

    expect(copy.kind).toBe(kind);
    expect(copy.title).toBe(title);
    expect(copy.description).toBe(fixture.note);
    expect(copy.description).not.toContain("调高上限试算");
  });

  it("只有真实 turnover 受限才提示调高上限试算", () => {
    const copy = rebalanceUnavailableCopy(rebalanceTurnoverBoundFixture.note);

    expect(copy.kind).toBe(REBALANCE_UNAVAILABLE_KIND.TURNOVER);
    expect(copy.title).toBe("当前换手约束下无可行调仓");
    expect(copy.description).toContain(rebalanceTurnoverBoundFixture.note);
    expect(copy.description).toContain("调高上限试算");
  });

  it("仅出现换手距离但实际为风格约束时，不误判 turnover", () => {
    const note = "调仓建议不可用:单期约束内无可行解;当前持仓与基准的单边换手距离≈12.0%、换手上限 turnover_max=20.0%;风格/行业主动暴露约束触界";
    const copy = rebalanceUnavailableCopy(note);

    expect(copy.kind).toBe(REBALANCE_UNAVAILABLE_KIND.OTHER);
    expect(copy.title).toBe("调仓建议暂不可用");
    expect(copy.description).toBe(note);
    expect(copy.description).not.toContain("调高上限试算");
  });
});
