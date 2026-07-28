import { describe, it, expect, vi, afterEach } from "vitest";
import type { ReactNode } from "react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter } from "react-router-dom";
import { render, screen, waitFor } from "@testing-library/react";
import { PriorityDecisions } from "./PriorityDecisions";
import { TodayPriority } from "./TodayPriority";

/**
 * FE-F3 今日页两处真形:
 * P1-07 「待执行决策」status 真值域(后端 TRADE_PLAN_STATUSES 无 PENDING·单值精确过滤)
 *   → DRAFT+ACTIVE 并发两查合并;原 status:"pending" 恒空。
 * P1-04 「今日优先级」priority ASC(小值=高优先,对齐服务端 ORDER BY priority ASC);原 desc 反序。
 */
function wrapper({ children }: { children: ReactNode }) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return (
    <MemoryRouter>
      <QueryClientProvider client={qc}>{children}</QueryClientProvider>
    </MemoryRouter>
  );
}

function stubFetch(byUrl: (url: string) => unknown) {
  const urls: string[] = [];
  vi.stubGlobal(
    "fetch",
    vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input instanceof Request ? input.url : input);
      urls.push(url);
      return new Response(JSON.stringify(byUrl(url)), { status: 200, headers: { "Content-Type": "application/json" } });
    }),
  );
  return urls;
}

describe("PriorityDecisions · P1-07 待执行=DRAFT+ACTIVE 并发两查(真值域)", () => {
  afterEach(() => vi.unstubAllGlobals());

  it("发 status=DRAFT 与 status=ACTIVE 两查(无 pending);合并渲两态、id desc 序", async () => {
    const urls = stubFetch((url) => {
      if (url.includes("status=DRAFT")) {
        return { rows: [{ id: 12, ts_code: "601012.SH", stock_name: "隆基绿能", direction: "SELL", status: "DRAFT", take_profit_price: 16 }], total: 1, limit: 5, offset: 0 };
      }
      if (url.includes("status=ACTIVE")) {
        return { rows: [{ id: 11, ts_code: "600519.SH", stock_name: "贵州茅台", direction: "BUY", status: "ACTIVE", take_profit_price: 1850 }], total: 1, limit: 5, offset: 0 };
      }
      return { rows: [], total: 0, limit: 5, offset: 0 };
    });
    render(<PriorityDecisions />, { wrapper });

    await waitFor(() => expect(screen.getByText("贵州茅台")).toBeInTheDocument());
    expect(screen.getByText("隆基绿能")).toBeInTheDocument();
    expect(screen.getByText("卖出")).toBeInTheDocument();
    expect(screen.getByText("买入")).toBeInTheDocument();
    expect(screen.queryByText("SELL")).not.toBeInTheDocument();
    expect(screen.queryByText("BUY")).not.toBeInTheDocument();
    const row = screen.getByRole("button", { name: /隆基绿能/ });
    expect(row).toHaveClass("transition-colors", "hover:bg-sunken");
    expect(row).not.toHaveClass("hover:opacity-75");

    const planUrls = urls.filter((u) => u.includes("/trade-plans"));
    expect(planUrls).toHaveLength(2);
    expect(planUrls.some((u) => u.includes("status=DRAFT"))).toBe(true);
    expect(planUrls.some((u) => u.includes("status=ACTIVE"))).toBe(true);
    expect(planUrls.every((u) => u.includes("limit=5") && u.includes("offset=0"))).toBe(true);
    expect(planUrls.some((u) => /status=pending/i.test(u))).toBe(false);

    // 合并序 = id desc(对齐服务端 ORDER BY id DESC):12 隆基 在 11 茅台 前
    const names = screen.getAllByText(/贵州茅台|隆基绿能/).map((n) => n.textContent);
    expect(names).toEqual(["隆基绿能", "贵州茅台"]);
  });

  it("单侧失败显示中文状态标签，请求参数仍保持 canonical 英文枚举", async () => {
    const urls: string[] = [];
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input instanceof Request ? input.url : input);
      urls.push(url);
      if (url.includes("status=DRAFT")) {
        return new Response(JSON.stringify({ detail: "failed" }), {
          status: 500,
          headers: { "Content-Type": "application/json" },
        });
      }
      return new Response(JSON.stringify({
        rows: [{ id: 11, ts_code: "600519.SH", stock_name: "贵州茅台", direction: "BUY", status: "ACTIVE", take_profit_price: 1850 }],
        total: 1,
        limit: 5,
        offset: 0,
      }), { status: 200, headers: { "Content-Type": "application/json" } });
    }));
    render(<PriorityDecisions />, { wrapper });

    expect(await screen.findByText("部分状态读取失败（草稿/生效中其一）")).toBeInTheDocument();
    expect(urls.some((url) => url.includes("status=DRAFT"))).toBe(true);
    expect(urls.some((url) => url.includes("status=ACTIVE"))).toBe(true);
    expect(urls.some((url) => /status=(?:草稿|生效中)/.test(url))).toBe(false);
  });
});

describe("TodayPriority · P1-04 priority ASC(小值=高优先)", () => {
  afterEach(() => vi.unstubAllGlobals());

  it("priority 3/1/2 → 渲染序 1,2,3(升序);null 沉底", async () => {
    stubFetch((url) => {
      if (url.includes("/action-queue")) {
        return [
          { id: 1, priority: 3, title: "低优事项" },
          { id: 2, priority: 1, title: "最高优事项" },
          { id: 3, priority: 2, title: "次优事项" },
          { id: 4, priority: null, title: "无优先级事项" },
        ];
      }
      return {};
    });
    render(<TodayPriority />, { wrapper });

    await waitFor(() => expect(screen.getByText(/最高优事项/)).toBeInTheDocument());
    const items = screen.getAllByRole("listitem").map((li) => li.textContent ?? "");
    expect(items[0]).toContain("最高优事项");
    expect(items[1]).toContain("次优事项");
    expect(items[2]).toContain("低优事项");
    expect(items[3]).toContain("无优先级事项");
  });
});
