import type { ReactNode } from "react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { attributionFixture } from "@/api/msw/portfolio-fixtures";
import { attributionSchema } from "@/api/schemas/portfolio";
import { PortfolioAttribution } from "./PortfolioAttribution";

const unavailable = {
  available: false,
  window: null,
  total_excess: null,
  specific_return: null,
  residual: null,
  note: "缺少可归因持仓样本。",
  factors: [],
};

function json(data: unknown) {
  return new Response(JSON.stringify(data), { status: 200, headers: { "Content-Type": "application/json" } });
}

function queryClient() {
  return new QueryClient({ defaultOptions: { queries: { retry: false } } });
}

function Wrapper({ client, children }: { client: QueryClient; children: ReactNode }) {
  return <QueryClientProvider client={client}>{children}</QueryClientProvider>;
}

afterEach(() => {
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

describe("FE-HANDOFF-029 attribution schema", () => {
  it("接受现役日期窗、strict percent 数字与恒 null t-stat", () => {
    expect(attributionSchema.parse(attributionFixture)).toEqual(attributionFixture);
    expect(attributionSchema.parse(unavailable)).toEqual(unavailable);
  });

  it.each([null, "", true, false, "0.82", Number.POSITIVE_INFINITY, Number.NaN])(
    "拒绝非法 contribution %p",
    (contribution) => {
      expect(attributionSchema.safeParse({
        ...attributionFixture,
        factors: [{ name: "Size", contribution, t_stat: null }],
      }).success).toBe(false);
    },
  );

  it.each(["", true, false, "2.14", Number.POSITIVE_INFINITY, Number.NaN])(
    "拒绝非法汇总数字 %p",
    (totalExcess) => {
      expect(attributionSchema.safeParse({ ...attributionFixture, total_excess: totalExcess }).success).toBe(false);
    },
  );

  it("拒绝伪 t-stat、伪日期窗及 available=false 夹带数据", () => {
    expect(attributionSchema.safeParse({ ...attributionFixture, factors: [{ name: "Size", contribution: 0.82, t_stat: 2.1 }] }).success).toBe(false);
    expect(attributionSchema.safeParse({ ...attributionFixture, window: "近 30 日" }).success).toBe(false);
    expect(attributionSchema.safeParse({ ...attributionFixture, window: "2026-02-29 ~ 2026-07-21" }).success).toBe(false);
    expect(attributionSchema.safeParse({ ...unavailable, residual: 0 }).success).toBe(false);
  });
});

describe("PortfolioAttribution truth states", () => {
  it("默认 12 月窗单次 GET，展示严格归因且 t-stat 诚实为 —", async () => {
    const fetchSpy = vi.fn((_input: RequestInfo | URL) => Promise.resolve(json(attributionFixture)));
    vi.stubGlobal("fetch", fetchSpy);
    const client = queryClient();
    render(<PortfolioAttribution accountId="7" />, { wrapper: ({ children }) => <Wrapper client={client}>{children}</Wrapper> });

    expect(await screen.findByText("Size")).toBeInTheDocument();
    expect(screen.getByText(/2025-07-21 ~ 2026-07-21/)).toBeInTheDocument();
    expect(screen.getByText(/当前接口不产出 t 值/)).toBeInTheDocument();
    expect(screen.getByText(/残差 0.04% 按引擎结果透传，未假装归零/)).toBeInTheDocument();
    expect(screen.getAllByText("—")).toHaveLength(attributionFixture.factors.length);
    expect(fetchSpy).toHaveBeenCalledTimes(1);
    const url = new URL(String(fetchSpy.mock.calls[0]?.[0]), "http://localhost");
    expect(url.pathname).toBe("/api/analytics/portfolio/attribution");
    expect(url.searchParams.get("account_id")).toBe("7");
    expect(url.searchParams.has("start_date")).toBe(false);
    expect(url.searchParams.has("end_date")).toBe(false);
    client.clear();
  });

  it("available=false 与坏承重响应均进入带原因的诚实空态", async () => {
    const fetchSpy = vi.fn()
      .mockResolvedValueOnce(json(unavailable))
      .mockResolvedValueOnce(json({ ...attributionFixture, total_excess: "2.14" }));
    vi.stubGlobal("fetch", fetchSpy);
    const warn = vi.spyOn(console, "warn").mockImplementation(() => undefined);

    const firstClient = queryClient();
    const first = render(<PortfolioAttribution accountId="8" />, { wrapper: ({ children }) => <Wrapper client={firstClient}>{children}</Wrapper> });
    expect(await screen.findByText("缺少可归因持仓样本。")).toBeInTheDocument();
    first.unmount();
    firstClient.clear();

    const secondClient = queryClient();
    render(<PortfolioAttribution accountId="9" />, { wrapper: ({ children }) => <Wrapper client={secondClient}>{children}</Wrapper> });
    expect(await screen.findByText("归因响应格式异常，未展示不可信数据。")).toBeInTheDocument();
    expect(screen.queryByText("Size")).not.toBeInTheDocument();
    expect(warn).toHaveBeenCalled();
    secondClient.clear();
  });

  it("available 数据保留缺失期间 note", async () => {
    vi.stubGlobal("fetch", vi.fn(() => Promise.resolve(json({
      ...attributionFixture,
      note: "部分月份缺少冻结 specific_returns；当前结果仅覆盖可用期间。",
    }))));
    const client = queryClient();
    render(<PortfolioAttribution accountId="10" />, { wrapper: ({ children }) => <Wrapper client={client}>{children}</Wrapper> });
    expect(await screen.findByText("部分月份缺少冻结 specific_returns；当前结果仅覆盖可用期间。")).toBeInTheDocument();
    client.clear();
  });

  it("切换账户取消旧请求，迟到 A 不覆盖 B 且每账户仅一 GET", async () => {
    let aborted = 0;
    const calls: string[] = [];
    vi.stubGlobal("fetch", vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
      const url = new URL(String(input), "http://localhost");
      const accountId = url.searchParams.get("account_id") ?? "";
      calls.push(accountId);
      if (accountId === "A") {
        return new Promise<Response>((_resolve, reject) => {
          init?.signal?.addEventListener("abort", () => {
            aborted += 1;
            reject(new DOMException("aborted", "AbortError"));
          }, { once: true });
        });
      }
      return Promise.resolve(json({ ...attributionFixture, factors: [{ name: "B 因子", contribution: 0.5, t_stat: null }] }));
    }));
    const client = queryClient();
    const view = render(<PortfolioAttribution accountId="A" />, { wrapper: ({ children }) => <Wrapper client={client}>{children}</Wrapper> });
    await waitFor(() => expect(calls).toEqual(["A"]));
    view.rerender(<PortfolioAttribution accountId="B" />);

    expect(await screen.findByText("B 因子")).toBeInTheDocument();
    expect(aborted).toBe(1);
    expect(calls).toEqual(["A", "B"]);
    expect(screen.queryByText("Size")).not.toBeInTheDocument();
    client.clear();
  });
});
