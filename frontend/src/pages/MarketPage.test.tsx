import { render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import MarketPage from "./MarketPage";

vi.mock("@/lib/marketClock", () => ({
  useMarketClock: () => ({ session: "open" }),
}));
vi.mock("@/features/market/MarketRankTab", () => ({ MarketRankTab: () => <div>榜单内容</div> }));
vi.mock("@/features/market/MarketFlowTab", () => ({ MarketFlowTab: () => <div>资金流内容</div> }));
vi.mock("@/features/market/MarketNewsTab", () => ({ MarketNewsTab: () => <div>资讯内容</div> }));
vi.mock("@/features/market/MarketEventsTab", () => ({ MarketEventsTab: () => <div>事件内容</div> }));

describe("MarketPage focus truth", () => {
  it("唯一焦点承载市场时段真值而非栏目装饰文案", () => {
    const view = render(<MarketPage />);
    const focus = view.container.querySelector(".shadow-elev-focus");
    expect(focus).toHaveTextContent("市场状态 · 交易中");
    expect(focus).not.toHaveTextContent("榜单 · 资金流 · 资讯 · 事件链");
    expect(view.container.querySelectorAll(".shadow-elev-focus")).toHaveLength(1);
    expect(screen.getByRole("tab", { name: "行情榜单" })).toBeInTheDocument();
  });
});
