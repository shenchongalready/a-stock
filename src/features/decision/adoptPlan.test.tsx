import { describe, it, expect, vi, afterEach } from "vitest";
import type { ReactNode } from "react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter } from "react-router-dom";
import { act, render, screen, fireEvent, waitFor } from "@testing-library/react";
import { AdoptPlanDialog } from "./AdoptPlanDialog";
import { AdjustPlanDialog } from "./AdjustPlanDialog";
import type { TradePlan } from "@/api/schemas/decision";

/**
 * FE-F101:①采纳建卡(预填/POST 必填三键/★引用与置信不随请求伪造=继承红线)
 * ②计划调整(★PATCH 字段名 plan_price/stop_loss_price/take_profit_price·非 price)+ link-trade。
 */
function wrapper({ children }: { children: ReactNode }) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } });
  return (
    <MemoryRouter>
      <QueryClientProvider client={qc}>{children}</QueryClientProvider>
    </MemoryRouter>
  );
}

function stubFetch(writeStatuses: number[] = [200]) {
  const calls: { url: string; method: string; body: Record<string, unknown> }[] = [];
  let postIndex = 0;
  vi.stubGlobal(
    "fetch",
    vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input instanceof Request ? input.url : input);
      const method = init?.method ?? "GET";
      calls.push({ url, method, body: init?.body ? JSON.parse(String(init.body)) : {} });
      const status = ["POST", "PATCH"].includes(method) && url.includes("/trade-plans")
        ? writeStatuses[Math.min(postIndex++, writeStatuses.length - 1)] ?? 200
        : 200;
      if (status >= 400) {
        return new Response(JSON.stringify({ detail: "建卡失败" }), { status, headers: { "Content-Type": "application/json" } });
      }
      return new Response(JSON.stringify({ id: 7101, ts_code: "600519.SH", status: "DRAFT", citations: [] }), {
        status: 200,
        headers: { "Content-Type": "application/json" },
      });
    }),
  );
  return calls;
}

const plan: TradePlan = {
  id: 12,
  ts_code: "600519.SH",
  stock_name: "贵州茅台",
  direction: "BUY",
  status: "ACTIVE",
  plan_price: 1700,
  stop_loss_price: 1620,
  take_profit_price: 1850,
  target_weight: null,
  position_pct: 0.15,
  realized_pnl_ratio: null,
  filled_shares: 0,
  fill_count: 0,
  simulated_pnl: null,
  simulated_return_ratio: null,
  confidence: 0.78,
  rationale: "旧理由",
  citations: [],
  source_report_id: 9,
  created_at: "2026-07-01T00:00:00Z",
};

describe("AdoptPlanDialog · FE-F101 ①采纳建卡", () => {
  afterEach(() => vi.unstubAllGlobals());

  it("预填显示 ts_code/来源报告/置信;提交 POST 必填三键 + 仓位 %→0-1;★体内无 citations/confidence(继承红线)", async () => {
    const calls = stubFetch();
    render(<AdoptPlanDialog adopt={{ ts_code: "600519.SH", source_report_id: 9, confidence: 0.78 }} open onClose={() => {}} />, { wrapper });
    expect(screen.getByText("600519.SH · 来源研判 #9")).toBeInTheDocument();
    expect(screen.getByText(/研判置信/)).toBeInTheDocument();

    fireEvent.change(screen.getByLabelText("方向"), { target: { value: "ADD" } });
    fireEvent.change(screen.getByLabelText(/目标仓位/), { target: { value: "15" } });
    fireEvent.click(screen.getByText("建卡(仅模拟)"));
    await waitFor(() => expect(calls.filter((c) => c.method === "POST")).toHaveLength(1), { timeout: 3000 });

    const post = calls.find((c) => c.method === "POST" && c.url.includes("/trade-plans"))!;
    expect(post.body.ts_code).toBe("600519.SH");
    expect(post.body.direction).toBe("ADD");
    expect(post.body.source_report_id).toBe(9);
    expect(post.body.position_pct).toBe(0.15); // 输入 15% → 契约 0-1 小数
    // ★继承红线:引用与置信由后端自 report 继承,请求体不携带(前端快照≠权威值)。
    expect("citations" in post.body).toBe(false);
    expect("confidence" in post.body).toBe(false);
  });

  it("同 tick 双调用同步 single-flight：只发一 POST、只关闭一次", async () => {
    const calls = stubFetch();
    const onClose = vi.fn();
    render(<AdoptPlanDialog adopt={{ ts_code: "600519.SH", source_report_id: 9 }} open onClose={onClose} />, { wrapper });
    const button = screen.getByRole("button", { name: "建卡(仅模拟)" });

    act(() => {
      button.click();
      button.click();
    });

    await waitFor(() => expect(calls.filter((call) => call.method === "POST")).toHaveLength(1));
    await waitFor(() => expect(onClose).toHaveBeenCalledTimes(1));
  });

  it("失败释放 single-flight，用户重试可再发一次并成功", async () => {
    const calls = stubFetch([500, 200]);
    const onClose = vi.fn();
    render(<AdoptPlanDialog adopt={{ ts_code: "600519.SH", source_report_id: 9 }} open onClose={onClose} />, { wrapper });

    fireEvent.click(screen.getByRole("button", { name: "建卡(仅模拟)" }));
    await waitFor(() => expect(calls.filter((call) => call.method === "POST")).toHaveLength(1));
    await waitFor(() => expect(screen.getByRole("button", { name: "建卡(仅模拟)" })).toBeEnabled());
    expect(onClose).not.toHaveBeenCalled();

    fireEvent.click(screen.getByRole("button", { name: "建卡(仅模拟)" }));
    await waitFor(() => expect(calls.filter((call) => call.method === "POST")).toHaveLength(2));
    await waitFor(() => expect(onClose).toHaveBeenCalledTimes(1));
  });

  it("负价/仓位越界显示字段错误且零 POST；修正边界后只发一次", async () => {
    const calls = stubFetch();
    render(<AdoptPlanDialog adopt={{ ts_code: "600519.SH", source_report_id: 9 }} open onClose={() => {}} />, { wrapper });
    fireEvent.change(screen.getByLabelText(/计划价/), { target: { value: "-1" } });
    fireEvent.change(screen.getByLabelText(/目标仓位/), { target: { value: "101" } });
    fireEvent.click(screen.getByRole("button", { name: "建卡(仅模拟)" }));

    expect(await screen.findByRole("alert", { name: "价格字段校验错误" })).toHaveTextContent("计划价不能小于 0");
    expect(screen.getByRole("alert")).toHaveTextContent("目标仓位 %不能超过 100");
    expect(calls.filter((call) => call.method === "POST")).toHaveLength(0);

    fireEvent.change(screen.getByLabelText(/计划价/), { target: { value: "0" } });
    fireEvent.change(screen.getByLabelText(/目标仓位/), { target: { value: "100" } });
    fireEvent.click(screen.getByRole("button", { name: "建卡(仅模拟)" }));
    await waitFor(() => expect(calls.filter((call) => call.method === "POST")).toHaveLength(1));
    expect(calls.find((call) => call.method === "POST")?.body).toMatchObject({ plan_price: 0, position_pct: 1 });
    expect(screen.queryByRole("alert", { name: "价格字段校验错误" })).toBeNull();
  });

  it("关闭后同一采纳对象重开保留草稿但不继承旧错误", async () => {
    const calls = stubFetch();
    const dialog = <AdoptPlanDialog adopt={{ ts_code: "600519.SH", source_report_id: 9 }} open onClose={() => {}} />;
    const view = render(dialog, { wrapper });
    fireEvent.change(screen.getByLabelText(/计划价/), { target: { value: "-1" } });
    fireEvent.click(screen.getByRole("button", { name: "建卡(仅模拟)" }));
    expect(await screen.findByRole("alert", { name: "价格字段校验错误" })).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "取消" }));
    view.rerender(<AdoptPlanDialog adopt={{ ts_code: "600519.SH", source_report_id: 9 }} open={false} onClose={() => {}} />);
    view.rerender(dialog);
    expect(screen.getByLabelText(/计划价/)).toHaveValue(-1);
    expect(screen.queryByRole("alert", { name: "价格字段校验错误" })).toBeNull();
    expect(calls.filter((call) => call.method === "POST")).toHaveLength(0);
  });
});

describe("DecisionPage · adoptFrom state 消费(防「命中 0」回归)", () => {
  afterEach(() => vi.unstubAllGlobals());

  it("带 adoptFrom state 落地 → 建卡表单打开;无 state → 不弹", async () => {
    stubFetch();
    const { default: DecisionPage } = await import("@/pages/DecisionPage");
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const { unmount } = render(
      <MemoryRouter initialEntries={[{ pathname: "/decision", state: { adoptFrom: { ts_code: "600519.SH", source_report_id: 9, confidence: 0.78 } } }]}>
        <QueryClientProvider client={qc}>
          <DecisionPage />
        </QueryClientProvider>
      </MemoryRouter>,
    );
    expect(await screen.findByText("采纳研判 · 建决策卡")).toBeInTheDocument();
    unmount();

    const qc2 = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(
      <MemoryRouter initialEntries={["/decision"]}>
        <QueryClientProvider client={qc2}>
          <DecisionPage />
        </QueryClientProvider>
      </MemoryRouter>,
    );
    expect(screen.queryByText("采纳研判 · 建决策卡")).toBeNull();
  });
});

describe("AdjustPlanDialog · FE-F101 ②调整 + 成交回填", () => {
  afterEach(() => vi.unstubAllGlobals());

  it("保存调整:PATCH 字段名 = plan_price/stop_loss_price/take_profit_price(无 price 键)", async () => {
    const calls = stubFetch();
    render(<AdjustPlanDialog plan={plan} open onOpenChange={() => {}} />, { wrapper });
    fireEvent.change(screen.getByLabelText("止损价"), { target: { value: "1650" } });
    fireEvent.click(screen.getByText("保存调整"));
    await waitFor(() => expect(calls.filter((c) => c.method === "PATCH")).toHaveLength(1), { timeout: 3000 });

    const patch = calls.find((c) => c.method === "PATCH")!;
    expect(patch.url).toContain("/trade-plans/12");
    expect(patch.body.plan_price).toBe(1700);
    expect(patch.body.stop_loss_price).toBe(1650);
    expect(patch.body.take_profit_price).toBe(1850);
    expect("price" in patch.body).toBe(false); // ★字段名坑:price 是 confirm 的,PATCH 无效
  });

  it("成交回填:POST /trade-plans/{id}/link-trade body {trade_id};空输入按钮禁用", async () => {
    const calls = stubFetch();
    render(<AdjustPlanDialog plan={plan} open onOpenChange={() => {}} />, { wrapper });
    const linkBtn = screen.getByText("关联成交").closest("button")!;
    expect(linkBtn).toBeDisabled();
    fireEvent.change(screen.getByLabelText(/成交记录 ID/), { target: { value: "345" } });
    fireEvent.click(screen.getByText("关联成交"));
    await waitFor(() => expect(calls.some((c) => c.url.includes("/link-trade"))).toBe(true), { timeout: 3000 });

    const link = calls.find((c) => c.url.includes("/link-trade"))!;
    expect(link.method).toBe("POST");
    expect(link.url).toContain("/trade-plans/12/link-trade");
    expect(link.body).toEqual({ trade_id: 345 });
  });

  it("空价格不进入 patch；负价零 PATCH、修正为合法 0 后只发一次", async () => {
    const emptyCalls = stubFetch();
    const emptyPlan = { ...plan, plan_price: null, stop_loss_price: null, take_profit_price: null };
    const first = render(<AdjustPlanDialog plan={emptyPlan} open onOpenChange={() => {}} />, { wrapper });
    fireEvent.click(screen.getByRole("button", { name: "保存调整" }));
    await waitFor(() => expect(emptyCalls.filter((call) => call.method === "PATCH")).toHaveLength(1));
    expect(emptyCalls.find((call) => call.method === "PATCH")?.body).toEqual({});
    first.unmount();
    vi.unstubAllGlobals();

    const calls = stubFetch();
    render(<AdjustPlanDialog plan={plan} open onOpenChange={() => {}} />, { wrapper });
    fireEvent.change(screen.getByLabelText("计划价"), { target: { value: "-1" } });
    fireEvent.click(screen.getByRole("button", { name: "保存调整" }));
    expect(await screen.findByRole("alert", { name: "价格字段校验错误" })).toHaveTextContent("计划价不能小于 0");
    expect(calls.filter((call) => call.method === "PATCH")).toHaveLength(0);

    fireEvent.change(screen.getByLabelText("计划价"), { target: { value: "0" } });
    fireEvent.click(screen.getByRole("button", { name: "保存调整" }));
    await waitFor(() => expect(calls.filter((call) => call.method === "PATCH")).toHaveLength(1));
    expect(calls.find((call) => call.method === "PATCH")?.body.plan_price).toBe(0);
  });

  it("关闭后清理本地字段错误且不发送请求", async () => {
    const calls = stubFetch();
    const view = render(<AdjustPlanDialog plan={plan} open onOpenChange={() => {}} />, { wrapper });
    fireEvent.change(screen.getByLabelText("止损价"), { target: { value: "-1" } });
    fireEvent.click(screen.getByRole("button", { name: "保存调整" }));
    expect(await screen.findByRole("alert", { name: "价格字段校验错误" })).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "取消" }));
    view.rerender(<AdjustPlanDialog plan={plan} open={false} onOpenChange={() => {}} />);
    view.rerender(<AdjustPlanDialog plan={plan} open onOpenChange={() => {}} />);
    expect(screen.getByLabelText("止损价")).toHaveValue(-1);
    expect(screen.queryByRole("alert", { name: "价格字段校验错误" })).toBeNull();
    expect(calls.filter((call) => call.method === "PATCH")).toHaveLength(0);
  });

  it("PATCH 失败后释放 pending，同对象人工重试只新增一次请求", async () => {
    const calls = stubFetch([500, 200]);
    render(<AdjustPlanDialog plan={plan} open onOpenChange={() => {}} />, { wrapper });
    const save = screen.getByRole("button", { name: "保存调整" });
    fireEvent.click(save);
    await waitFor(() => expect(calls.filter((call) => call.method === "PATCH")).toHaveLength(1));
    await waitFor(() => expect(save).toBeEnabled());
    fireEvent.click(save);
    await waitFor(() => expect(calls.filter((call) => call.method === "PATCH")).toHaveLength(2));
  });
});
