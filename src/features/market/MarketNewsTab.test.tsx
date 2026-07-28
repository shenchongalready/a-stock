import { MemoryRouter } from "react-router-dom";
import { act, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { NewsRow } from "@/api/schemas/news";
import { MarketNewsList } from "./MarketNewsTab";

const NOW = new Date("2026-07-10T12:00:00+08:00");

function row(id: number, title: string, publishedAt: string | null, createdAt: string | null = null): NewsRow {
  return {
    id,
    title,
    summary: null,
    source: "来源日测试",
    url: null,
    published_at: publishedAt,
    created_at: createdAt,
    sentiment: null,
    matched_ts_codes: [],
    matched_stocks: [],
    related_ts_codes: null,
    related_industries: null,
    themes: null,
  };
}

function renderRows(rows: NewsRow[], now: number | Date = NOW) {
  return render(
    <MemoryRouter>
      <MarketNewsList rows={rows} now={now} />
    </MemoryRouter>,
  );
}

function renderRuntimeRows(rows: NewsRow[]) {
  return render(
    <MemoryRouter>
      <MarketNewsList rows={rows} />
    </MemoryRouter>,
  );
}

describe("MarketNewsList · source-time freshness", () => {
  afterEach(() => vi.useRealTimers());

  it("前三行都旧时零 live/pulse，后排新鲜行仍 live 但不动画", () => {
    const { container } = renderRows([
      row(1, "一月源日期", "2026-01-10T12:00:00+08:00"),
      row(2, "二月源日期", "2026-02-10T12:00:00+08:00"),
      row(3, "三月源日期", "2026-03-10T12:00:00+08:00"),
      row(4, "后排十分钟前", "2026-07-10T11:50:00+08:00"),
    ]);

    expect(container.querySelectorAll(".bg-live")).toHaveLength(1);
    expect(container.querySelectorAll(".animate-pulse")).toHaveLength(0);
    expect(screen.getByText("一月源日期")).toBeInTheDocument();
    expect(screen.getByText("后排十分钟前")).toBeInTheDocument();
  });

  it("四行都新鲜时全部 live，但仅前三行动画", () => {
    const rows = Array.from({ length: 4 }, (_, index) =>
      row(index + 1, `新鲜新闻 ${index + 1}`, `2026-07-10T11:${50 + index}:00+08:00`),
    );
    const { container } = renderRows(rows);

    expect(container.querySelectorAll(".bg-live")).toHaveLength(4);
    expect(container.querySelectorAll(".animate-pulse")).toHaveLength(3);
  });

  it("时间严格取 published_at ?? created_at，历史相对时间不被改写", () => {
    vi.useFakeTimers();
    vi.setSystemTime(NOW);
    const { container } = renderRows([
      row(1, "published 优先", "2026-01-10T12:00:00+08:00", "2026-07-10T11:55:00+08:00"),
      row(2, "created 回退", null, "2026-07-10T11:55:00+08:00"),
    ]);
    const items = container.querySelectorAll("li");

    expect(items[0]?.querySelector(".bg-live")).toBeNull();
    expect(items[1]?.querySelector(".bg-live")).not.toBeNull();
    expect(screen.getByText("6 个月前")).toBeInTheDocument();
  });

  it("不改变 props 时在最近 live 行越过 SLA 后自动撤销 live/pulse", () => {
    vi.useFakeTimers();
    vi.setSystemTime(NOW);
    const { container } = renderRuntimeRows([
      row(1, "还剩一秒到期", "2026-07-10T11:45:01+08:00"),
    ]);

    expect(container.querySelectorAll(".bg-live")).toHaveLength(1);
    expect(container.querySelectorAll(".animate-pulse")).toHaveLength(1);
    act(() => vi.advanceTimersByTime(1_000));
    expect(container.querySelectorAll(".bg-live")).toHaveLength(1);
    act(() => vi.advanceTimersByTime(1));
    expect(container.querySelectorAll(".bg-live")).toHaveLength(0);
    expect(container.querySelectorAll(".animate-pulse")).toHaveLength(0);
    expect(vi.getTimerCount()).toBe(0);
  });

  it("多条 live 行只按最近到期点调度，之后接续下一条", () => {
    vi.useFakeTimers();
    vi.setSystemTime(NOW);
    const { container } = renderRuntimeRows([
      row(1, "最近到期", "2026-07-10T11:45:01+08:00"),
      row(2, "稍后到期", "2026-07-10T11:45:02+08:00"),
    ]);

    expect(vi.getTimerCount()).toBe(1);
    act(() => vi.advanceTimersByTime(1_001));
    const items = container.querySelectorAll("li");
    expect(items[0]?.querySelector(".bg-live")).toBeNull();
    expect(items[1]?.querySelector(".bg-live")).not.toBeNull();
    expect(vi.getTimerCount()).toBe(1);
  });

  it("卸载清理到期 timer，显式固定 now 不启动生产 timer", () => {
    vi.useFakeTimers();
    vi.setSystemTime(NOW);
    const liveRows = [row(1, "即将到期", "2026-07-10T11:45:01+08:00")];
    const production = renderRuntimeRows(liveRows);

    expect(vi.getTimerCount()).toBe(1);
    production.unmount();
    expect(vi.getTimerCount()).toBe(0);

    renderRows(liveRows, NOW);
    expect(vi.getTimerCount()).toBe(0);
  });
});
