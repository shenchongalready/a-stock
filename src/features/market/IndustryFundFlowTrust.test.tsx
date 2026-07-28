import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { render, screen } from "@testing-library/react";
import { IndustryFundFlowPct, industryFundFlowTrustMeta } from "./IndustryFundFlowTrust";

describe("industryFundFlowTrustMeta", () => {
  beforeEach(() => {
    vi.useFakeTimers();
    vi.setSystemTime(new Date("2026-07-15T10:30:00+08:00"));
  });

  afterEach(() => vi.useRealTimers());

  it("按 source_quality 映射四态徽标与不可用空态", () => {
    expect(industryFundFlowTrustMeta("live")).toMatchObject({ label: "东财实时", tone: "live", unavailable: false });
    expect(industryFundFlowTrustMeta("degraded_semantics")).toMatchObject({
      label: "备用源·口径近似",
      tone: "warn",
      unavailable: false,
    });
    expect(industryFundFlowTrustMeta("stale_cache", "2026-07-15T09:30:00+08:00")).toMatchObject({
      label: "缓存数据 · 1 小时前",
      tone: "neutral",
      unavailable: false,
    });
    expect(industryFundFlowTrustMeta("unavailable")).toMatchObject({
      label: "行业资金流不可用",
      unavailable: true,
    });
  });
});

describe("IndustryFundFlowPct", () => {
  it("备胎径 main_net_pct=null 显破折号而非 0", () => {
    render(<IndustryFundFlowPct value={null} />);
    expect(screen.getByText("—")).toBeInTheDocument();
    expect(screen.queryByText("0.00%")).not.toBeInTheDocument();
  });
});
