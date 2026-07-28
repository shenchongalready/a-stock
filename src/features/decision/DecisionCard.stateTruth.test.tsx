import type { ReactNode } from "react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import {
  getTradePlanCapabilities,
  linkTradePlanSchema,
  tradePlanSchema,
  type TradePlan,
  type TradePlanStatus,
} from "@/api/schemas/decision";
import { DecisionCard } from "./DecisionCard";

vi.mock("@/api/quote-center", () => ({ useQuote: () => null }));

const basePlan = {
  id: 11,
  ts_code: "600519.SH",
  stock_name: "贵州茅台",
  direction: "BUY",
  status: "DRAFT",
  plan_price: 1680,
  stop_loss_price: 1600,
  take_profit_price: 1850,
  filled_shares: 0,
  fill_count: 0,
  simulated_pnl: null,
  simulated_return_ratio: null,
  citations: [],
};

function planWithStatus(status: TradePlanStatus): TradePlan {
  return tradePlanSchema.parse({ ...basePlan, status });
}

function wrapper({ children }: { children: ReactNode }) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } });
  return <QueryClientProvider client={client}>{children}</QueryClientProvider>;
}

describe("K-23 trade plan strict schema", () => {
  it("接受 canonical 六态与严格累计/模拟数值，link 只接受 QUEUED/FILLED 完整计划", () => {
    for (const status of ["DRAFT", "ACTIVE", "QUEUED", "FILLED", "EXPIRED", "ABANDONED"] as const) {
      expect(tradePlanSchema.safeParse({ ...basePlan, status }).success).toBe(true);
    }
    expect(tradePlanSchema.safeParse({ ...basePlan, filled_shares: null, fill_count: null }).success).toBe(true);
    expect(linkTradePlanSchema.safeParse({ ...basePlan, status: "QUEUED", filled_shares: 40, fill_count: 1 }).success).toBe(true);
    expect(linkTradePlanSchema.safeParse({ ...basePlan, status: "FILLED", filled_shares: 100, fill_count: 2 }).success).toBe(true);
    expect(linkTradePlanSchema.safeParse({ ...basePlan, status: "ACTIVE" }).success).toBe(false);
    const { id: _id, ...missingId } = { ...basePlan, status: "QUEUED" };
    expect(linkTradePlanSchema.safeParse(missingId).success).toBe(false);
  });

  it.each([
    ["status", null],
    ["status", "UNKNOWN"],
    ["filled_shares", "40"],
    ["filled_shares", true],
    ["filled_shares", ""],
    ["filled_shares", -1],
    ["filled_shares", Infinity],
    ["fill_count", "2"],
    ["fill_count", false],
    ["fill_count", ""],
    ["fill_count", -1],
    ["fill_count", 1.5],
    ["simulated_pnl", "12.5"],
    ["simulated_pnl", true],
    ["simulated_pnl", Infinity],
    ["simulated_return_ratio", "0.1"],
    ["simulated_return_ratio", false],
    ["simulated_return_ratio", NaN],
  ])("拒绝非法 %s=%j", (field, value) => {
    expect(tradePlanSchema.safeParse({ ...basePlan, [field]: value }).success).toBe(false);
  });

  it("GET additive 字段可省略；link 写响应缺字段不能冒充完整 TradePlan", () => {
    for (const field of ["filled_shares", "fill_count", "simulated_pnl", "simulated_return_ratio"] as const) {
      const candidate: Record<string, unknown> = { ...basePlan };
      delete candidate[field];
      expect(tradePlanSchema.safeParse(candidate).success).toBe(true);
      expect(linkTradePlanSchema.safeParse({ ...candidate, status: "QUEUED" }).success).toBe(false);
    }
  });
});

describe("DecisionCard K-23 action matrix", () => {
  it.each([
    ["DRAFT", "草稿"],
    ["ACTIVE", "生效中"],
    ["QUEUED", "部分成交"],
    ["FILLED", "已成交"],
    ["EXPIRED", "已过期"],
    ["ABANDONED", "已放弃"],
  ] as const)("%s 只在展示层中文化为 %s", (status, label) => {
    render(<DecisionCard plan={planWithStatus(status)} />, { wrapper });
    expect(screen.getByText(label)).toHaveAttribute("title", status);
    expect(screen.queryByText(status)).toBeNull();
    expect(screen.getByText("买入")).toHaveAttribute("title", "BUY");
    expect(screen.queryByText("BUY")).toBeNull();
  });

  it("SELL 中文化但值不变，未知方向保留原文和 title", () => {
    const sell = tradePlanSchema.parse({ ...basePlan, direction: "SELL" });
    const unknown = tradePlanSchema.parse({ ...basePlan, direction: "HOLD" });
    const first = render(<DecisionCard plan={sell} />, { wrapper });
    expect(screen.getByText("卖出")).toHaveAttribute("title", "SELL");
    first.unmount();
    render(<DecisionCard plan={unknown} />, { wrapper });
    expect(screen.getByText("HOLD")).toHaveAttribute("title", "HOLD");
  });

  it.each([
    ["DRAFT", { canAdjust: true, canConfirm: true, canFinalize: true, canLinkTrade: false }],
    ["ACTIVE", { canAdjust: true, canConfirm: false, canFinalize: false, canLinkTrade: true }],
    ["QUEUED", { canAdjust: true, canConfirm: false, canFinalize: false, canLinkTrade: true }],
    ["FILLED", { canAdjust: false, canConfirm: false, canFinalize: false, canLinkTrade: false }],
    ["EXPIRED", { canAdjust: false, canConfirm: false, canFinalize: false, canLinkTrade: false }],
    ["ABANDONED", { canAdjust: false, canConfirm: false, canFinalize: false, canLinkTrade: false }],
    ["UNKNOWN", { canAdjust: false, canConfirm: false, canFinalize: false, canLinkTrade: false }],
    [undefined, { canAdjust: false, canConfirm: false, canFinalize: false, canLinkTrade: false }],
  ])("%s 能力 fail-closed", (status, expected) => {
    expect(getTradePlanCapabilities(status)).toEqual(expected);
  });

  it("DRAFT 只提供确认与调整，调整弹窗不提供关联成交", () => {
    render(<DecisionCard plan={planWithStatus("DRAFT")} />, { wrapper });
    expect(screen.getByRole("button", { name: "确认执行" })).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "调整" }));
    const dialog = screen.getByRole("dialog");
    expect(within(dialog).queryByLabelText(/成交记录 ID/)).toBeNull();
  });

  it.each(["ACTIVE", "QUEUED"] as const)("%s 只提供调整，弹窗允许关联成交", (status) => {
    render(<DecisionCard plan={planWithStatus(status)} />, { wrapper });
    expect(screen.queryByRole("button", { name: "确认执行" })).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "调整" }));
    expect(within(screen.getByRole("dialog")).getByLabelText(/成交记录 ID/)).toBeInTheDocument();
  });

  it.each(["FILLED", "EXPIRED", "ABANDONED"] as const)("%s 为只读卡，不挂写入 dialog", (status) => {
    render(<DecisionCard plan={planWithStatus(status)} />, { wrapper });
    expect(screen.queryByRole("button", { name: "确认执行" })).toBeNull();
    expect(screen.queryByRole("button", { name: "调整" })).toBeNull();
    expect(screen.queryByRole("dialog")).toBeNull();
  });
});
