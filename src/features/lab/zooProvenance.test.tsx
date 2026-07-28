import { describe, it, expect, vi, afterEach, beforeEach } from "vitest";
import type { ReactNode } from "react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { LabFactors } from "./LabFactors";
import { quantFactorsFixture, quantFactorsLegacyQfqFixture } from "@/api/msw/lab-fixtures";
import { quantFactorCatalogSchema, type QuantFactorDefinition } from "@/api/schemas/quant";

/**
 * FE-F4-ZOO-CATALOG-COMPLETE:目录真量 452；Phase-3 的 78/77 只是 IC 目标/可用集，不再冒充目录总数。
 * 三锚真值 + 单次默认窗口 GET + 虚拟表 count + 部分加载提示共同守门。
 */
const virtualProbe = vi.hoisted(() => ({ counts: [] as number[] }));
vi.mock("@tanstack/react-virtual", () => ({
  useVirtualizer: (opts: { count: number; estimateSize: () => number }) => {
    virtualProbe.counts.push(opts.count);
    return {
      getTotalSize: () => opts.count * opts.estimateSize(),
      getVirtualItems: () =>
        Array.from({ length: opts.count }, (_, index) => ({
          index,
          key: index,
          size: opts.estimateSize(),
          start: index * opts.estimateSize(),
        })),
      measureElement: () => {},
    };
  },
}));

function wrapper({ children }: { children: ReactNode }) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return <QueryClientProvider client={qc}>{children}</QueryClientProvider>;
}

function stubCatalog(body: unknown) {
  const calls: Array<{ url: string; method: string }> = [];
  vi.stubGlobal(
    "fetch",
    vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const u = String(input instanceof Request ? input.url : input);
      calls.push({ url: u, method: init?.method ?? "GET" });
      const payload = u.includes("/quant/factors") ? body : u.includes("factor-conclusions") ? { items: [] } : {};
      return new Response(JSON.stringify(payload), { status: 200, headers: { "Content-Type": "application/json" } });
    }),
  );
  return calls;
}

function confirmedRow(id: string): QuantFactorDefinition {
  const row = quantFactorsFixture.rows.find((candidate) => candidate.id === id);
  if (!row) throw new Error(`missing confirmed fixture anchor: ${id}`);
  return row;
}

/** 仅供虚拟化压力测试；synthetic rows 不得进入共享 MSW handler。 */
function makeSyntheticCatalog() {
  const rows: QuantFactorDefinition[] = Array.from({ length: 452 }, (_, index) => {
    const suffix = String(index + 1).padStart(3, "0");
    return { id: `test_synthetic_${suffix}`, zoo: "test-synthetic", nickname: `Synthetic#${suffix}` };
  });
  rows[0] = confirmedRow("gtja191_016");
  rows[137] = confirmedRow("gtja191_138");
  rows[200] = confirmedRow("alpha101_097");
  return { ...quantFactorsFixture, rows };
}

describe("fixture 镜像 unitfix 新真值锚(056 ⑪)", () => {
  it("只保留确认锚行，同时诚实声明目录 452 + 四 Zoo 真计数", () => {
    const c = quantFactorCatalogSchema.parse(quantFactorsFixture);
    expect(c.total).toBe(452);
    expect(c.rows.length).toBeLessThan(c.total);
    expect(c.limit).toBe(500);
    expect(c.counts).toEqual({ academic: 6, alpha101: 101, gtja191: 191, qlib158: 154 });
    expect(c.query_version).toBe("alpha_zoo_v2_unitfix");
    const byId = new Map(c.rows.map((r) => [r.id, r]));
    expect(byId.has("academic_cma")).toBe(true);
    expect(byId.has("qlib158_wvma60")).toBe(true);
    expect(byId.has("academic_001")).toBe(false);
    expect(byId.has("qlib158_001")).toBe(false);
    expect(byId.get("gtja191_016")?.mean_rank_ic).toBe(0.048226);
    expect(byId.get("gtja191_016")?.positive_rank_ic_ratio).toBe(0.7578);
    expect(byId.get("gtja191_138")?.mean_rank_ic).toBe(-0.063415);
    expect(byId.get("gtja191_138")?.positive_rank_ic_ratio).toBe(0.3906);
    expect(byId.get("alpha101_097")?.ic_available).toBe(false);
    expect(byId.get("alpha101_050")?.mean_rank_ic).toBeNull(); // 未确认数值保持 null，不臆造
  });
});

describe("LabFactors · Zoo provenance 双展示径", () => {
  beforeEach(() => {
    virtualProbe.counts.length = 0;
  });
  afterEach(() => vi.unstubAllGlobals());

  it("默认单次目录 GET 不带 limit=100，452 行全进虚拟 model；100 后 GTJA 可选且零 bench POST", async () => {
    const syntheticCatalog = makeSyntheticCatalog();
    expect(syntheticCatalog.rows.findIndex((row) => row.id === "gtja191_138")).toBeGreaterThan(100);
    const calls = stubCatalog(syntheticCatalog);
    const { container } = render(<LabFactors />, { wrapper });
    await waitFor(() => expect(screen.getByText("GTJA#016")).toBeInTheDocument());

    const catalogCalls = calls.filter((call) => call.url.includes("/quant/factors") && !call.url.includes("/bench"));
    expect(catalogCalls).toHaveLength(1);
    expect(new URL(catalogCalls[0]!.url).searchParams.has("limit")).toBe(false);
    expect(virtualProbe.counts).toContain(452);
    expect(screen.queryByText(/目录仅加载/)).toBeNull();

    expect(screen.getByText("v2_unitfix")).toBeInTheDocument(); // 左卡 Badge
    // 两处文案:左卡(无前缀)+右栏尾注(带 v2_unitfix: 前缀)
    expect(screen.getAllByText(/修正 amount\/vol 单位口径;历史 v2 值口径不同,不可直接对比。/)).toHaveLength(2);
    expect(container.textContent).toContain("0.048"); // Top 锚 RankIC(digits 3)
    expect(container.textContent).toContain("75.78%"); // Top 锚正 IC 率
    expect(container.textContent).toContain("-0.063"); // Bottom 锚
    expect(screen.getByText("Alpha#097")).toBeInTheDocument();

    fireEvent.click(screen.getByText("GTJA#138"));
    expect(screen.getByText("IC 时序 · gtja191_138")).toBeInTheDocument();
    expect(calls.filter((call) => call.method === "POST" && call.url.includes("/quant/factors/bench"))).toHaveLength(0);
  });

  it("rows.length < total 时明示部分加载，不把 100 行伪装成完整目录", async () => {
    const syntheticCatalog = makeSyntheticCatalog();
    stubCatalog({ ...syntheticCatalog, rows: syntheticCatalog.rows.slice(0, 100), limit: 100 });
    render(<LabFactors />, { wrapper });
    expect(await screen.findByText(/目录仅加载 100\/452/)).toBeInTheDocument();
    expect(virtualProbe.counts).toContain(100);
  });

  it("旧 qfq 版本:两处 provenance 均不渲(Phase 3 前不提前挂)", async () => {
    stubCatalog(quantFactorsLegacyQfqFixture);
    render(<LabFactors />, { wrapper });
    await waitFor(() => expect(screen.getByText("GTJA#016")).toBeInTheDocument());
    expect(screen.queryByText("v2_unitfix")).toBeNull();
    expect(screen.queryByText(/修正 amount\/vol 单位口径/)).toBeNull();
  });
});
