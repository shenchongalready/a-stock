import type { ReactNode } from "react";
import { fireEvent, render, screen } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { useDailyQuotes, useIntraday } from "@/api/hooks/symbol";
import { SymbolChart, intradaySourceLabel } from "./SymbolChart";

vi.mock("@/api/hooks/symbol", () => ({
  useIntraday: vi.fn(),
  useDailyQuotes: vi.fn(),
}));

vi.mock("@/components/charts/SuperChartLazy", () => ({
  SuperChart: ({ source, freshness }: { source?: ReactNode; freshness?: ReactNode }) => (
    <div>{source}{freshness}</div>
  ),
}));

vi.mock("@/components/data/SourceBadge", () => ({
  SourceBadge: ({ label, endpoint }: { label: string; endpoint?: string }) => <span>{label}|{endpoint}</span>,
}));

vi.mock("@/components/data/FreshnessBadge", () => ({
  FreshnessBadge: ({ at }: { at?: string | number | Date | null }) => <span>新鲜度:{String(at)}</span>,
}));

describe("FUNC-005 P2-02 · SymbolChart 来源与新鲜度", () => {
  beforeEach(() => {
    vi.mocked(useIntraday).mockReturnValue({
      data: {
        trade_date: "2026-07-17",
        prev_close: 100,
        today_points: [],
        previous_points: [],
        source: { primary: "sina_minline+sina_1m_kline", fallback: "tencent_minute", notes: ["today_points_from_sina_minline"] },
        fetched_at: "2026-07-17T10:30:00",
      },
      isPending: false,
      isError: false,
      refetch: vi.fn(),
    } as never);
    vi.mocked(useDailyQuotes).mockReturnValue({
      data: [
        { trade_date: "2026-07-17", open: 101, high: 103, low: 99, close: 102 },
        { trade_date: "2026-07-16", open: 100, high: 102, low: 98, close: 101 },
      ],
      isPending: false,
      isError: false,
      refetch: vi.fn(),
    } as never);
  });

  it("分时读实际新浪源与 fetched_at，切日 K 后改显 Tushare 日线与行尾 trade_date", () => {
    render(<SymbolChart code="600519.SH" />);

    expect(screen.getByText("新浪分时|/quote/intraday/{code}")).toBeInTheDocument();
    expect(screen.getByText("新鲜度:2026-07-17T10:30:00")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "日 K" }));

    expect(screen.getByText("Tushare 日线|/stocks/{code}/daily-quotes")).toBeInTheDocument();
    expect(screen.getByText("新鲜度:2026-07-17")).toBeInTheDocument();
    expect(screen.queryByText("新浪分时|/quote/intraday/{code}")).not.toBeInTheDocument();
  });

  it("notes 命中腾讯回退时如实标注", () => {
    expect(intradaySourceLabel({
      primary: "sina_minline+sina_1m_kline",
      fallback: "tencent_minute",
      notes: ["today_points_from_tencent_minute"],
    })).toBe("腾讯分时 · 回退");
  });
});
