import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { premarketBriefFixture } from "@/api/msw/fixtures";
import { PremarketBrief } from "./PremarketBrief";

function renderBrief() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <PremarketBrief />
    </QueryClientProvider>,
  );
}

function response(status: number, body: unknown) {
  return new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
}

describe("PremarketBrief · latest 三态", () => {
  afterEach(() => vi.unstubAllGlobals());

  it("404 是诚实待生成空态", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => response(404, { detail: "not found" })));
    renderBrief();
    expect(await screen.findByText("今日简报待生成")).toBeInTheDocument();
    expect(screen.queryByText("简报读取失败")).not.toBeInTheDocument();
  });

  it("500 保持错误态而非伪装空态", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => response(500, { detail: "boom" })));
    renderBrief();
    expect(await screen.findByText("简报读取失败")).toBeInTheDocument();
    expect(screen.queryByText("今日简报待生成")).not.toBeInTheDocument();
  });

  it("200 严格解析后正常渲染", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => response(200, premarketBriefFixture)));
    renderBrief();
    await waitFor(() => expect(screen.getByText(premarketBriefFixture.title)).toBeInTheDocument());
    expect(screen.getByText("AI 盘前简报")).toBeInTheDocument();
  });

  it("坏装饰时间不放倒正文/引用/置信度/其他 provenance，raw 零泄露", async () => {
    const badNews = "RAW-BAD-NEWS-016B";
    vi.stubGlobal("fetch", vi.fn(async () => response(200, {
      ...premarketBriefFixture,
      report_dates: {
        report_date: "2026-06-26",
        market_data_as_of: "2026-06-25",
        news_cutoff_at: badNews,
      },
    })));
    renderBrief();

    expect(await screen.findByText(premarketBriefFixture.title)).toBeInTheDocument();
    expect(screen.getByText("系统公共市场")).toBeInTheDocument();
    expect(screen.getByText("行情截至 2026-06-25(上一交易日)")).toBeInTheDocument();
    expect(screen.getByText("新闻时间异常")).toBeInTheDocument();
    expect(screen.getByText("70%")).toBeInTheDocument();
    expect(await screen.findByText("市场综述")).toBeInTheDocument();
    expect(screen.getByText("北向资金连续 3 日净流入")).toBeInTheDocument();
    expect(document.body.textContent).not.toContain(badNews);
  });
});
