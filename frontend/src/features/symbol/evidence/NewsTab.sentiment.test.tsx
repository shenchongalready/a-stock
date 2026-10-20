import { render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { describe, expect, it } from "vitest";
import type { NewsRow } from "@/api/schemas/news";
import { SymbolNewsList } from "./NewsTab";

function row(id: number, sentiment: string): NewsRow {
  return {
    id, sentiment, title: `新闻 ${id}`, summary: null, source: "测试源", url: null,
    published_at: "2026-07-22T09:00:00+08:00", created_at: null,
    matched_ts_codes: [], matched_stocks: [], related_ts_codes: null,
    related_industries: null, themes: null,
  };
}

describe("SymbolNewsList · sentiment 单一真相", () => {
  it("与 Market 相同词得到相同 bull/bear/neutral tone", () => {
    render(
      <MemoryRouter>
        <SymbolNewsList code="600519.SH" rows={[row(1, "偏多"), row(2, "看空"), row(3, "震荡")]} />
      </MemoryRouter>,
    );
    expect(screen.getByText("偏多")).toHaveClass("text-bull-text");
    expect(screen.getByText("看空")).toHaveClass("text-bear-text");
    expect(screen.getByText("震荡")).toHaveClass("text-secondary");
  });
});
