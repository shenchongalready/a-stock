import { describe, it, expect, vi, afterEach } from "vitest";
import type { ReactNode } from "react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, fireEvent, waitFor } from "@testing-library/react";
import { LabFactors } from "./LabFactors";

// jsdom 无布局:useVirtualizer 量 scrollElement 高 0 → 渲 0 行;mock 成全量展开(仅测试用,不改产码)。
vi.mock("@tanstack/react-virtual", () => ({
  useVirtualizer: (opts: { count: number; estimateSize: () => number }) => ({
    getTotalSize: () => opts.count * opts.estimateSize(),
    getVirtualItems: () =>
      Array.from({ length: opts.count }, (_, index) => ({ index, key: index, size: opts.estimateSize(), start: index * opts.estimateSize() })),
    measureElement: () => {},
  }),
}));

/**
 * F-P0-1 止血(★安全红线):bench = 后端重算 + 写快照,禁挂载/选中自动 POST。
 * 真核硬门的单测镜像:①挂载零 POST /quant/factors/bench;②点「查看 IC」恰一次;
 * ③切因子回占位、不自动再 POST。
 */
function wrapper({ children }: { children: ReactNode }) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return <QueryClientProvider client={qc}>{children}</QueryClientProvider>;
}

function stubFetch() {
  const benchPosts: string[] = [];
  vi.stubGlobal(
    "fetch",
    vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const u = String(input instanceof Request ? input.url : input);
      let body: unknown = {};
      if (u.includes("/quant/factors/bench")) {
        benchPosts.push(String(init?.body ?? ""));
        body = { task: { id: 7001 }, dispatch: null };
      } else if (u.includes("/quant/factors")) {
        body = {
          rows: [
            { id: "mom_20", zoo: "price", nickname: "20日动量", guard_status: "admitted", mean_rank_ic: 0.032, positive_rank_ic_ratio: 0.55 },
            { id: "rev_5", zoo: "price", nickname: "5日反转", guard_status: "admitted", mean_rank_ic: -0.011, positive_rank_ic_ratio: 0.48 },
          ],
          total: 2,
          limit: 100,
          offset: 0,
          counts: { price: 2 },
        };
      } else if (u.includes("/analytics/research/factor-conclusions")) {
        body = { items: [] };
      } else if (u.includes("/tasks/7001")) {
        body = { id: 7001, status: "succeeded", result: { factors: [{ factor_id: "mom_20", ic_series: [{ date: "2026-07-01", ic: 0.05 }, { date: "2026-07-02", ic: -0.02 }] }] } };
      }
      return new Response(JSON.stringify(body), { status: 200, headers: { "Content-Type": "application/json" } });
    }),
  );
  return benchPosts;
}

describe("LabFactors · F-P0-1 bench 止血(挂载零 POST·显式触发一次·切因子不自动拉)", () => {
  afterEach(() => vi.unstubAllGlobals());

  it("挂载 + 首因子选中:catalog 内联 IC 正常渲,零 POST bench,IC 卡显「点击查看 IC」占位", async () => {
    const benchPosts = stubFetch();
    render(<LabFactors />, { wrapper });
    await waitFor(() => expect(screen.getByText("20日动量")).toBeInTheDocument(), { timeout: 3000 });
    // 表格 RankIC 列来自 catalog 已内联缓存(只读)——不依赖 bench。
    expect(screen.getByText("点击查看 IC")).toBeInTheDocument();
    // ★硬门镜像:挂载/选中零 bench POST。
    expect(benchPosts).toHaveLength(0);
  });

  it("点「查看 IC · 触发重算」→ 恰一次 POST bench → 轮询 task → 图渲;切因子回占位不自动再 POST", async () => {
    const benchPosts = stubFetch();
    render(<LabFactors />, { wrapper });
    await waitFor(() => expect(screen.getByText("20日动量")).toBeInTheDocument(), { timeout: 3000 });

    fireEvent.click(screen.getByText(/查看 IC · 触发重算/));
    await waitFor(() => expect(benchPosts).toHaveLength(1), { timeout: 3000 });
    expect(benchPosts[0]).toContain("mom_20");
    // task succeeded 后占位消失(进入 DataBlock 结果流)。
    await waitFor(() => expect(screen.queryByText("点击查看 IC")).toBeNull(), { timeout: 3000 });

    // 切到另一因子:armedId ≠ activeId → 回占位,且零新增 POST(选中不自动重算)。
    fireEvent.click(screen.getByText("5日反转"));
    await waitFor(() => expect(screen.getByText("点击查看 IC")).toBeInTheDocument(), { timeout: 3000 });
    expect(benchPosts).toHaveLength(1);
  });
});
