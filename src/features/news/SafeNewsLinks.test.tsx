import type { ReactElement } from "react";
import { render, screen, within } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { describe, expect, it } from "vitest";
import type { NewsRow } from "@/api/schemas/news";
import { MarketNewsList } from "@/features/market/MarketNewsTab";
import { HoldingsNewsList } from "@/features/today/HoldingsNews";
import { SymbolNewsList } from "@/features/symbol/evidence/NewsTab";
import { TargetedNewsList } from "./TargetedNews";

const NOW = new Date("2026-07-10T12:00:00+08:00");

function row(id: number, title: string, url: string | null, relatedIndustries: string[] | null): NewsRow {
  return {
    id,
    title,
    summary: null,
    source: `来源 ${id}`,
    url,
    published_at: "2026-07-10T11:55:00+08:00",
    created_at: null,
    sentiment: null,
    matched_ts_codes: [],
    matched_stocks: [],
    related_ts_codes: null,
    related_industries: relatedIndustries,
    themes: null,
  };
}

const rows = [
  row(1, "安全来源一", "https://source.example/news/1", [" 半导体 ", "人工智能", "半导体"]),
  row(2, "安全来源二", "https://source.example/news/2", ["新能源"]),
  row(3, "坏来源静态", "javascript:alert(3)", []),
  row(4, "缺来源静态", null, null),
];

const surfaces: Array<[string, () => ReactElement]> = [
  ["MarketNews", () => <MemoryRouter><MarketNewsList rows={rows} now={NOW} /></MemoryRouter>],
  ["TargetedNews", () => <TargetedNewsList rows={rows} scope="600519.SH" />],
  ["Symbol News", () => <SymbolNewsList rows={rows} code="600519.SH" />],
  ["HoldingsNews", () => <HoldingsNewsList rows={rows} />],
];

describe.each(surfaces)("%s · 行级来源 URL", (_surface, renderSurface) => {
  it("安全标题只打开本行精确来源，坏/缺 URL 保持静态且不回退其他行", () => {
    render(renderSurface());

    const first = screen.getByRole("link", { name: "安全来源一" });
    const second = screen.getByRole("link", { name: "安全来源二" });
    expect(first).toHaveAttribute("href", "https://source.example/news/1");
    expect(second).toHaveAttribute("href", "https://source.example/news/2");
    for (const link of [first, second]) {
      expect(link).toHaveAttribute("target", "_blank");
      expect(link).toHaveAttribute("rel", "noopener noreferrer");
    }
    expect(screen.getByText("坏来源静态").closest("a")).toBeNull();
    expect(screen.getByText("缺来源静态").closest("a")).toBeNull();

    const firstRow = screen.getByText("安全来源一").closest("li");
    const secondRow = screen.getByText("安全来源二").closest("li");
    const badRow = screen.getByText("坏来源静态").closest("li");
    const missingRow = screen.getByText("缺来源静态").closest("li");
    expect(firstRow).not.toBeNull();
    expect(secondRow).not.toBeNull();
    expect(badRow).not.toBeNull();
    expect(missingRow).not.toBeNull();
    expect(within(firstRow!).getByRole("list", { name: "相关行业：半导体、人工智能" })).toBeInTheDocument();
    expect(within(secondRow!).getByRole("list", { name: "相关行业：新能源" })).toBeInTheDocument();
    expect(within(secondRow!).queryByText("半导体")).toBeNull();
    expect(within(badRow!).queryByRole("list", { name: /相关行业/ })).toBeNull();
    expect(within(missingRow!).queryByRole("list", { name: /相关行业/ })).toBeNull();
  });
});
