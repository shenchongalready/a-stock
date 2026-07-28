import { act, render, screen } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import TodayPage from "./TodayPage";

vi.mock("@/features/today/CommandStrip", () => ({ CommandStrip: () => null }));
vi.mock("@/features/today/TodayTodo", () => ({ TodayTodo: () => null }));
vi.mock("@/features/today/WatchTable", () => ({ WatchTable: () => null }));
vi.mock("@/features/today/PremarketBrief", () => ({ PremarketBrief: () => null }));
vi.mock("@/features/today/SectorHeatmap", () => ({ SectorHeatmap: () => null }));
vi.mock("@/features/today/TodayPriority", () => ({ TodayPriority: () => null }));
vi.mock("@/features/today/PriorityDecisions", () => ({ PriorityDecisions: () => null }));
vi.mock("@/features/today/MarketBreadth", () => ({ MarketBreadth: () => null }));
vi.mock("@/features/today/HoldingsNews", () => ({ HoldingsNews: () => null }));
vi.mock("@/features/today/RecentReports", () => ({ RecentReports: () => null }));
vi.mock("@/features/today/MarketTape", () => ({ MarketTape: () => null }));

describe("Today session 响应市场边界", () => {
  beforeEach(() => {
    vi.useFakeTimers();
    vi.setSystemTime(new Date("2026-07-20T11:29:59+08:00"));
    Object.defineProperty(document, "visibilityState", { configurable: true, value: "visible" });
    vi.stubGlobal("IntersectionObserver", class {
      observe() {}
      unobserve() {}
      disconnect() {}
    });
  });

  afterEach(() => {
    vi.unstubAllGlobals();
    vi.useRealTimers();
  });

  it("11:30/13:00/15:00 自动切文案，只有实时 session 脉冲", async () => {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(
      <QueryClientProvider client={client}>
        <MemoryRouter><TodayPage /></MemoryRouter>
      </QueryClientProvider>,
    );
    expect(screen.getByText("今日 · 交易中")).toBeInTheDocument();
    expect(screen.getByText("今日 · 交易中").previousElementSibling).toHaveClass("animate-pulse");

    await act(async () => vi.advanceTimersByTimeAsync(1_000));
    expect(screen.getByText("今日 · 午休")).toBeInTheDocument();
    expect(screen.getByText("今日 · 午休").previousElementSibling).not.toHaveClass("animate-pulse");
    await act(async () => vi.advanceTimersByTimeAsync(90 * 60_000));
    expect(screen.getByText("今日 · 交易中")).toBeInTheDocument();
    await act(async () => vi.advanceTimersByTimeAsync(2 * 60 * 60_000));
    expect(screen.getByText("今日 · 已收盘")).toBeInTheDocument();
    expect(screen.getByText("今日 · 已收盘").previousElementSibling).not.toHaveClass("animate-pulse");
    client.clear();
  });
});
