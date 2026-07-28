import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import type { ReactNode } from "react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";
import { reportDetailFixture, reportRetractedFixture, reportRowFixture } from "@/api/msw/fixtures";
import { reportsListFixture, reportsWithFirstDetailFixture } from "@/api/msw/lab-fixtures";
import { reportListWithFirstDetailSchema } from "@/api/schemas/reports";
import { LabLibrary } from "@/features/lab/LabLibrary";
import { SymbolVerdict } from "@/features/symbol/SymbolVerdict";
import { useReports } from "./reports";

vi.mock("@/api/hooks/watchlist", () => ({ useStageByCode: () => new Map() }));

function json(data: unknown) {
  return new Response(JSON.stringify(data), { status: 200, headers: { "Content-Type": "application/json" } });
}

function renderWithClient(children: ReactNode) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } });
  const view = render(
    <MemoryRouter>
      <QueryClientProvider client={client}>{children}</QueryClientProvider>
    </MemoryRouter>,
  );
  return { ...view, client };
}

function LegacyReportsProbe() {
  const reports = useReports({ limit: 5 });
  return <output aria-label="旧报告数量">{reports.data?.length ?? "loading"}</output>;
}

describe("FE-PERF-CONSUME-001 · K-14 首条详情合包", () => {
  afterEach(() => {
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
  });

  it("严格形拒绝 ID 不一致、非首行夹详情和损坏详情，合法合包通过", () => {
    expect(reportListWithFirstDetailSchema.safeParse(reportsWithFirstDetailFixture).success).toBe(true);

    const mismatched = [
      { ...reportRowFixture, initial_detail: { ...reportDetailFixture, id: reportRowFixture.id + 1 } },
    ];
    expect(reportListWithFirstDetailSchema.safeParse(mismatched).success).toBe(false);

    const secondRow = reportsListFixture[1];
    const nonFirstDetail = [
      reportsWithFirstDetailFixture[0],
      { ...secondRow, initial_detail: { ...reportDetailFixture, ...secondRow } },
    ];
    expect(reportListWithFirstDetailSchema.safeParse(nonFirstDetail).success).toBe(false);

    const { content_markdown: _omitted, ...damagedDetail } = reportDetailFixture;
    const damaged = [{ ...reportRowFixture, initial_detail: damagedDetail }];
    expect(reportListWithFirstDetailSchema.safeParse(damaged).success).toBe(false);

    const malformedCitation = [{
      ...reportRowFixture,
      initial_detail: { ...reportDetailFixture, citations: ["not-an-object"] },
    }];
    expect(reportListWithFirstDetailSchema.safeParse(malformedCitation).success).toBe(false);
  });

  it("Lab 冷挂载仅一条合包 GET，并预填精确详情缓存", async () => {
    const requests: string[] = [];
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input instanceof Request ? input.url : input);
      requests.push(url);
      return json(reportsWithFirstDetailFixture);
    }));

    const { client } = renderWithClient(<LabLibrary />);
    expect(await screen.findByText("买入观察。")).toBeInTheDocument();
    expect(screen.getByText("报告引用")).toBeInTheDocument();
    expect(screen.getByText("贵州茅台 2024 年年度报告")).toBeInTheDocument();
    expect(requests).toHaveLength(1);
    const params = new URL(requests[0]!).searchParams;
    expect(params.get("limit")).toBe("50");
    expect(params.get("include_first_detail")).toBe("true");
    expect(client.getQueryData(["report", reportRowFixture.id])).toMatchObject({ id: reportRowFixture.id, content_markdown: reportDetailFixture.content_markdown });
  });

  it("Symbol 冷挂载仅一条带过滤条件的合包 GET", async () => {
    const requests: string[] = [];
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input instanceof Request ? input.url : input);
      requests.push(url);
      return json([reportsWithFirstDetailFixture[0]]);
    }));

    const { client } = renderWithClient(<SymbolVerdict code="600519.SH" />);
    expect(await screen.findByText("采纳为决策卡")).toBeInTheDocument();
    expect(screen.getByText("报告引用")).toBeInTheDocument();
    expect(screen.getByText("贵州茅台 2024 年年度报告")).toBeInTheDocument();
    expect(requests).toHaveLength(1);
    const params = new URL(requests[0]!).searchParams;
    expect(params.get("ts_code")).toBe("600519.SH");
    expect(params.get("report_type")).toBe("stock_analysis");
    expect(params.get("limit")).toBe("1");
    expect(params.get("include_first_detail")).toBe("true");
    expect(client.getQueryData(["report", reportRowFixture.id])).toMatchObject({ id: reportRowFixture.id });
  });

  it("空列表保持一条 GET；竞态省略合包时诚实回退独立详情 GET", async () => {
    const emptyRequests: string[] = [];
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
      emptyRequests.push(String(input instanceof Request ? input.url : input));
      return json([]);
    }));
    const empty = renderWithClient(<LabLibrary />);
    expect(await screen.findByText("暂无报告")).toBeInTheDocument();
    expect(emptyRequests).toHaveLength(1);
    empty.unmount();

    const fallbackRequests: string[] = [];
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input instanceof Request ? input.url : input);
      fallbackRequests.push(url);
      return json(new URL(url).pathname === `/api/reports/${reportRowFixture.id}` ? reportDetailFixture : [reportRowFixture]);
    }));
    renderWithClient(<LabLibrary />);
    expect(await screen.findByText("买入观察。")).toBeInTheDocument();
    expect(screen.getByText("贵州茅台 2024 年年度报告")).toBeInTheDocument();
    expect(fallbackRequests.map((url) => new URL(url).pathname)).toEqual(["/api/reports", `/api/reports/${reportRowFixture.id}`]);
  });

  it("独立详情的非对象报告引用进入诚实错误态", async () => {
    const requests: string[] = [];
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input instanceof Request ? input.url : input);
      requests.push(url);
      return json(new URL(url).pathname === `/api/reports/${reportRowFixture.id}`
        ? { ...reportDetailFixture, citations: ["not-an-object"] }
        : [reportRowFixture]);
    }));

    renderWithClient(<SymbolVerdict code="600519.SH" />);
    expect(await screen.findByText("研判读取失败")).toBeInTheDocument();
    expect(screen.queryByText("报告引用")).not.toBeInTheDocument();
    expect(requests.map((url) => new URL(url).pathname)).toEqual(["/api/reports", `/api/reports/${reportRowFixture.id}`]);
  });

  it("选择非首行才取对应详情；快速切换 Abort 旧请求且旧响应不覆盖", async () => {
    const requests: string[] = [];
    let secondSignal: AbortSignal | undefined;
    let resolveSecond: ((response: Response) => void) | undefined;
    const thirdRow = reportsListFixture[2]!;
    const secondDetail = {
      ...reportDetailFixture,
      ...reportsListFixture[1],
      content_markdown: "SECOND_OLD_BODY",
      sections: [],
      citations: [{ id: "second-citation", title: "SECOND_OLD_CITATION" }],
    };
    const thirdDetail = {
      ...reportDetailFixture,
      ...thirdRow,
      content_markdown: "THIRD_CURRENT_BODY",
      sections: [],
      citations: [{ id: "third-citation", title: "THIRD_CURRENT_CITATION" }],
    };
    vi.stubGlobal("fetch", vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input instanceof Request ? input.url : input);
      requests.push(url);
      const path = new URL(url).pathname;
      if (path === "/api/reports") return Promise.resolve(json(reportsWithFirstDetailFixture));
      if (path === "/api/reports/2") {
        secondSignal = init?.signal ?? undefined;
        return new Promise<Response>((resolve) => { resolveSecond = resolve; });
      }
      if (path === "/api/reports/3") return Promise.resolve(json(thirdDetail));
      return Promise.reject(new Error(`unexpected request: ${url}`));
    }));

    renderWithClient(<LabLibrary />);
    expect(await screen.findByText("买入观察。")).toBeInTheDocument();
    fireEvent.click(screen.getByText("盘前简报 · 2026-06-25").closest("button")!);
    await waitFor(() => expect(requests.some((url) => new URL(url).pathname === "/api/reports/2")).toBe(true));
    fireEvent.click(screen.getByText("国产 AI 算力扩产链 · 事件研报").closest("button")!);
    expect(await screen.findByText("THIRD_CURRENT_BODY")).toBeInTheDocument();
    expect(screen.getByText("THIRD_CURRENT_CITATION")).toBeInTheDocument();
    expect(secondSignal?.aborted).toBe(true);

    await act(async () => {
      resolveSecond?.(json(secondDetail));
      await Promise.resolve();
    });
    expect(screen.getByText("THIRD_CURRENT_BODY")).toBeInTheDocument();
    expect(screen.queryByText("SECOND_OLD_BODY")).not.toBeInTheDocument();
    expect(screen.queryByText("SECOND_OLD_CITATION")).not.toBeInTheDocument();
    expect(requests.map((url) => new URL(url).pathname)).toEqual(["/api/reports", "/api/reports/2", "/api/reports/3"]);
  });

  it("RETRACTED 合包仍渲 tombstone，正文、引用和采纳入口零泄露", async () => {
    const leaked = {
      ...reportRetractedFixture,
      content_markdown: "LEAK_RETRACTED_BODY",
      sections: [{
        key: "leak",
        title: "LEAK_SECTION",
        content: "LEAK_CONTENT",
        status: "ok",
        missing_reason: null,
        citations: [{ title: "LEAK_SECTION_CITATION" }],
      }],
      citations: [{ title: "LEAK_REPORT_CITATION" }],
    };
    const bundled = [{ ...reportRowFixture, status: "RETRACTED", initial_detail: leaked }];
    const fetchSpy = vi.fn(async () => json(bundled));
    vi.stubGlobal("fetch", fetchSpy);

    renderWithClient(<SymbolVerdict code="600519.SH" />);
    expect(await screen.findByText("报告已撤回")).toBeInTheDocument();
    expect(fetchSpy).toHaveBeenCalledTimes(1);
    expect(screen.queryByText("LEAK_RETRACTED_BODY")).not.toBeInTheDocument();
    expect(screen.queryByText("LEAK_SECTION")).not.toBeInTheDocument();
    expect(screen.queryByText("LEAK_SECTION_CITATION")).not.toBeInTheDocument();
    expect(screen.queryByText("LEAK_REPORT_CITATION")).not.toBeInTheDocument();
    expect(screen.queryByText("采纳为决策卡")).not.toBeInTheDocument();
  });

  it("默认 false 的 useReports 请求、查询键与列表处理保持原样", async () => {
    const requests: string[] = [];
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
      requests.push(String(input instanceof Request ? input.url : input));
      return json(reportsListFixture);
    }));

    const { client } = renderWithClient(<LegacyReportsProbe />);
    expect(await screen.findByText(String(reportsListFixture.length))).toBeInTheDocument();
    expect(requests).toHaveLength(1);
    expect(new URL(requests[0]!).searchParams.get("include_first_detail")).toBeNull();
    expect(client.getQueryData(["reports", { limit: 5 }])).toHaveLength(reportsListFixture.length);
  });
});
