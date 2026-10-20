import { fireEvent, render, screen, within } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { describe, expect, it, vi } from "vitest";
import type { NewsRow } from "@/api/schemas/news";
import { MarketNewsTab } from "./MarketNewsTab";

const newsMocks = vi.hoisted(() => ({ rows: [] as NewsRow[] }));

vi.mock("@/api/hooks/news", () => ({
  useNews: () => ({ data: newsMocks.rows, isPending: false, isError: false, refetch: vi.fn() }),
  useHoldingsNews: () => ({ data: { news: [] }, isPending: false, isError: false, refetch: vi.fn() }),
}));
vi.mock("@/api/hooks/market", () => ({
  useMacroEventProbabilities: () => ({ data: { rows: [], disclaimer: null }, isPending: false, isError: false, refetch: vi.fn() }),
}));

function row(id: number, title: string, sentiment: string): NewsRow {
  return {
    id, title, sentiment, summary: null, source: "测试源", url: null,
    published_at: "2026-07-22T09:00:00+08:00", created_at: null,
    matched_ts_codes: [], matched_stocks: [], related_ts_codes: null,
    related_industries: null, themes: null,
  };
}

describe("MarketNewsTab · sentiment 单一真相", () => {
  it("Badge tone 与利好筛选都消费统一函数", () => {
    newsMocks.rows = [row(1, "正面消息", "正面"), row(2, "偏多消息", "偏多"), row(3, "看空消息", "看空")];
    render(<MemoryRouter><MarketNewsTab /></MemoryRouter>);
    expect(screen.getByText("正面")).toHaveClass("text-bull-text");
    expect(screen.getByText("看空")).toHaveClass("text-bear-text");

    fireEvent.mouseDown(screen.getByRole("tab", { name: "利好" }), { button: 0, ctrlKey: false });
    const panel = screen.getByRole("tabpanel");
    expect(within(panel).getByText("正面消息")).toBeInTheDocument();
    expect(within(panel).getByText("偏多消息")).toBeInTheDocument();
    expect(within(panel).queryByText("看空消息")).toBeNull();
  });
});
