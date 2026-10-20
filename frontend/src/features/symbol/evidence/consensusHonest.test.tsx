import { describe, it, expect, vi, afterEach } from "vitest";
import type { ReactNode } from "react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter } from "react-router-dom";
import { render, screen, waitFor } from "@testing-library/react";
import { NewsTab } from "./NewsTab";
import { researchSignalsSchema } from "@/api/schemas/research";
import { researchSignalsFixture } from "@/api/msw/symbol-fixtures";

/**
 * FE-F4-CONSENSUS(FUNC-004 P1-3):target_price_consensus 真形=对象(七键)——
 * 原 rnum 臆造 number 使真响应 parse 炸 → parseOr 整包退 {items:[]} → 机构评级面自上线恒空。
 * 修后:真形对象 parse 成功+区间渲;consensus 坏形整体 .catch(null) 只丢共识,不连坐机构列表。
 */
function wrapper({ children }: { children: ReactNode }) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return (
    <MemoryRouter>
      <QueryClientProvider client={qc}>{children}</QueryClientProvider>
    </MemoryRouter>
  );
}

function stubFetch(signalsBody: unknown) {
  vi.stubGlobal(
    "fetch",
    vi.fn(async (input: RequestInfo | URL) => {
      const u = String(input instanceof Request ? input.url : input);
      const body = u.includes("/research/stocks/") ? signalsBody : u.includes("/news") ? [] : {};
      return new Response(JSON.stringify(body), { status: 200, headers: { "Content-Type": "application/json" } });
    }),
  );
}

describe("schema · 真形与坏形反例", () => {
  it("真形对象(fixture 镜像)parse 成功:七键在,count=3、区间 1900–2100、sources 3 条", () => {
    const r = researchSignalsSchema.parse(researchSignalsFixture);
    const c = r.summary?.target_price_consensus;
    expect(c).not.toBeNull();
    expect(c?.count).toBe(3);
    expect(c?.low).toBe(1900);
    expect(c?.high).toBe(2100);
    expect(c?.avg_mid).toBe(2000);
    expect(c?.sources).toHaveLength(3);
  });

  it("★反例:consensus 坏形(旧臆造 number 1980)→ 整包 parse 仍成功、consensus=null、items 不连坐", () => {
    const bad = { ...researchSignalsFixture, summary: { ...researchSignalsFixture.summary, target_price_consensus: 1980 } };
    const r = researchSignalsSchema.parse(bad); // 不 throw——.catch(null) 把坏形只折在共识一键
    expect(r.summary?.target_price_consensus).toBeNull();
    expect(r.items).toHaveLength(3);
  });
});

describe("NewsTab 机构评级面 · 渲染", () => {
  afterEach(() => vi.unstubAllGlobals());

  it("真形:渲「3 家」+ 区间 1,900.00–2,100.00;机构列表照渲", async () => {
    stubFetch(researchSignalsFixture);
    const { container } = render(<NewsTab code="600519.SH" />, { wrapper });
    await waitFor(() => expect(screen.getByText("中金公司")).toBeInTheDocument());

    expect(container.textContent).toContain("目标价共识 3 家");
    expect(container.textContent).toContain("1,900.00");
    expect(container.textContent).toContain("2,100.00");
  });

  it("★consensus 坏形(number):机构列表仍渲(不再整包退空「暂无机构评级」),共识行不渲", async () => {
    stubFetch({ ...researchSignalsFixture, summary: { ...researchSignalsFixture.summary, target_price_consensus: 1980 } });
    const { container } = render(<NewsTab code="600519.SH" />, { wrapper });
    await waitFor(() => expect(screen.getByText("中金公司")).toBeInTheDocument());

    expect(screen.queryByText("暂无机构评级")).toBeNull();
    expect(container.textContent).not.toContain("目标价共识");
  });

  it("区间缺退 avg_mid 单值:{count:2, avg_mid:88.5, 其余 null} → 「2 家 · 88.50(均值)」", async () => {
    stubFetch({
      ...researchSignalsFixture,
      summary: {
        ...researchSignalsFixture.summary,
        target_price_consensus: { count: 2, low: null, high: null, avg_low: null, avg_high: null, avg_mid: 88.5, sources: [] },
      },
    });
    const { container } = render(<NewsTab code="600519.SH" />, { wrapper });
    await waitFor(() => expect(screen.getByText("中金公司")).toBeInTheDocument());

    expect(container.textContent).toContain("目标价共识 2 家");
    expect(container.textContent).toContain("88.50");
    expect(container.textContent).toContain("(均值)");
  });
});
