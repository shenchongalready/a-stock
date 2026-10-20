import type { ReactNode } from "react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, renderHook, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { announcementInsightSchema, fundFlowSchema } from "@/api/schemas/symbol";
import { reportDetailSchema } from "@/api/schemas/reports";
import { useAnnouncementInsights, useFundFlow } from "@/api/hooks/symbol";
import { usePremarketLatest } from "@/api/hooks/reports";
import { premarketBriefDegradedFixture } from "@/api/msw/fixtures";
import { AnnouncementInsightList } from "./EventTab";
import { FundFlowUnavailable } from "./FundTab";
import { SectorDigestSection } from "@/features/today/PremarketBrief";

const RAW = "RAW-017B-/srv/app.py-DSN-SQL-token-secret";

function createHarness() {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return {
    queryClient,
    wrapper: ({ children }: { children: ReactNode }) => <QueryClientProvider client={queryClient}>{children}</QueryClientProvider>,
  };
}

const rawAnnouncement = {
  announcement_type: "分红方案",
  title: "合法公告标题",
  ann_date: "2026-07-18",
  key_points: ["合法业务要点"],
  risk_level: "低",
  metrics: {
    dividend_ratio: 75,
    parse_status: "parsed",
    page_count: 8,
    pdf_path: RAW,
    pdf_url: `https://user:secret@example.test/${RAW}`,
    parse_error: RAW,
    parser: RAW,
    warnings: [RAW],
    score_reasons: [RAW],
    evidence_snippets: [RAW],
    unknown_scalar: RAW,
  },
};

describe("safe public projection · DOM/cache zero raw", () => {
  afterEach(() => vi.unstubAllGlobals());

  it("公告/Fund/Premarket 保留合法业务信息，原始技术字段不进 DOM/title/aria", () => {
    const announcement = announcementInsightSchema.parse(rawAnnouncement);
    const fund = fundFlowSchema.parse({ error: `provider traceback ${RAW}`, points: [] });
    const report = reportDetailSchema.parse({
      ...premarketBriefDegradedFixture,
      title: "合法盘前标题",
      sector_digests_meta: {
        ...premarketBriefDegradedFixture.sector_digests_meta,
        degrade_reasons: [{ stage: "sector_digest_llm", reason: RAW }],
      },
    });
    const { container } = render(
      <>
        <AnnouncementInsightList rows={[announcement]} />
        <FundFlowUnavailable reason={fund.error ?? "数据源暂时不可用"} />
        <SectorDigestSection digests={[]} meta={report.sector_digests_meta} />
      </>,
    );

    expect(screen.getByText("合法公告标题")).toBeInTheDocument();
    expect(screen.getByText("合法业务要点")).toBeInTheDocument();
    expect(screen.getByText(/分红比例%/)).toBeInTheDocument();
    expect(screen.getByText(/解析完成/)).toBeInTheDocument();
    expect(screen.getByText(/数据源鉴权失败/)).toBeInTheDocument();
    expect(screen.getByText(/数据源暂时不可用/)).toBeInTheDocument();
    expect(screen.getByText("赛道摘要生成暂不可用")).toBeInTheDocument();
    expect(container.innerHTML).not.toContain(RAW);
    expect(container.innerHTML).not.toContain("技术详情");
  });

  it("三条真实 hook 解析链在写入 QueryClient 前剔除 raw marker", async () => {
    const rawReport = {
      ...premarketBriefDegradedFixture,
      sector_digests_meta: {
        ...premarketBriefDegradedFixture.sector_digests_meta,
        degrade_reasons: [{ stage: "sector_digest_llm", reason: RAW }],
      },
    };
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input instanceof Request ? input.url : input);
      const data = url.includes("announcement-insights")
        ? [rawAnnouncement]
        : url.includes("fund-flow")
          ? { error: `provider traceback ${RAW}`, points: [] }
          : rawReport;
      return new Response(JSON.stringify(data), { status: 200, headers: { "Content-Type": "application/json" } });
    }));
    const harness = createHarness();
    const { result } = renderHook(() => ({
      announcement: useAnnouncementInsights("600519.SH"),
      fund: useFundFlow("600519.SH"),
      report: usePremarketLatest(),
    }), { wrapper: harness.wrapper });

    await waitFor(() => {
      expect(result.current.announcement.isSuccess).toBe(true);
      expect(result.current.fund.isSuccess).toBe(true);
      expect(result.current.report.isSuccess).toBe(true);
    });
    const cache = JSON.stringify(harness.queryClient.getQueryCache().getAll().map((query) => query.state.data));
    expect(cache).not.toContain(RAW);
    expect(cache).toContain("合法公告标题");
    expect(cache).toContain("赛道摘要生成暂不可用");
  });
});
