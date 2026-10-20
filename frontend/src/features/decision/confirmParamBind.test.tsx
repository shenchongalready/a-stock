import { describe, it, expect, vi, afterEach } from "vitest";
import type { ReactNode } from "react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, fireEvent, waitFor } from "@testing-library/react";
import { ConfirmExecuteDialog } from "./ConfirmExecuteDialog";
import { tradePlanSchema } from "@/api/schemas/decision";
import { confirmSimulateOkFixture } from "@/api/msw/decision-fixtures";

/**
 * FE-F3 P1-06(★红线):verdict 只对「模拟时那组参数」有效——price/stop/target 任一变更即清
 * 旧 verdict+模拟面、写入按钮回「未校验 · 请重新模拟」。焊死绕道:先模拟低价拿 ok →
 * 改高价 → 旧 verdict 不得放行新参数。
 */
function wrapper({ children }: { children: ReactNode }) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } });
  return <QueryClientProvider client={qc}>{children}</QueryClientProvider>;
}

const plan = tradePlanSchema.parse({
  id: 11, ts_code: "600519.SH", stock_name: "贵州茅台", direction: "买入", status: "DRAFT",
  plan_price: 1680, stop_loss_price: 1600, take_profit_price: 1850,
  filled_shares: 0, fill_count: 0, simulated_pnl: null, simulated_return_ratio: null,
});

function stubConfirm(body: unknown, statuses: number[] = [200]) {
  const calls: { url: string; method: string; body: Record<string, unknown> }[] = [];
  let confirmIndex = 0;
  vi.stubGlobal(
    "fetch",
    vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input instanceof Request ? input.url : input);
      calls.push({ url, method: init?.method ?? "GET", body: init?.body ? JSON.parse(String(init.body)) : {} });
      if (url.includes("/confirm")) {
        const status = statuses[Math.min(confirmIndex++, statuses.length - 1)] ?? 200;
        return new Response(JSON.stringify(status >= 400 ? { detail: "模拟失败" } : body), {
          status, headers: { "Content-Type": "application/json" },
        });
      }
      return new Response(JSON.stringify({}), { status: 200, headers: { "Content-Type": "application/json" } });
    }),
  );
  return calls;
}

const confirmCalls = (calls: { url: string; method: string; body: Record<string, unknown> }[]) =>
  calls.filter((call) => call.method === "POST" && call.url.includes("/confirm"));

describe("ConfirmExecuteDialog · 参数-verdict 绑定(FE-F3 P1-06 ★红线)", () => {
  afterEach(() => vi.unstubAllGlobals());

  it("模拟 ok 放行 → 改委托价 → 旧 verdict 不放行:写入禁用 +「未校验 · 请重新模拟」+ 模拟面清空,且不自动重发模拟", async () => {
    const calls = stubConfirm(confirmSimulateOkFixture);
    render(<ConfirmExecuteDialog plan={plan} open onOpenChange={() => {}} />, { wrapper });

    fireEvent.click(screen.getByText("模拟校验"));
    await waitFor(() => expect(screen.getByText("校验通过")).toBeInTheDocument());
    const writeBtn = screen.getByText("写入决策日志").closest("button")!;
    expect(writeBtn).not.toBeDisabled();

    fireEvent.change(screen.getByLabelText("委托价"), { target: { value: "1750" } });
    expect(screen.getByText("写入决策日志").closest("button")!).toBeDisabled();
    expect(screen.getByText("写入决策日志").closest("button")!).toHaveAttribute("title", "未校验 · 请重新模拟");
    expect(screen.queryByText("校验通过")).toBeNull();
    expect(confirmCalls(calls)).toHaveLength(1); // 改价只废旧 verdict,不静默替用户重发模拟
  });

  it("模拟 block 阻断 → 改止损 → 旧 block 面不残留、按钮仍禁用(文案换「未校验」)→ 重新模拟后面回归", async () => {
    const calls = stubConfirm({ ...confirmSimulateOkFixture, verdict: "block" });
    render(<ConfirmExecuteDialog plan={plan} open onOpenChange={() => {}} />, { wrapper });

    fireEvent.click(screen.getByText("模拟校验"));
    await waitFor(() => expect(screen.getByText("校验阻断")).toBeInTheDocument());
    expect(screen.getByText("写入决策日志").closest("button")!).toBeDisabled();

    fireEvent.change(screen.getByLabelText("止损"), { target: { value: "1550" } });
    expect(screen.queryByText("校验阻断")).toBeNull(); // 旧结果对新参数无效,不残留误导
    const writeBtn = screen.getByText("写入决策日志").closest("button")!;
    expect(writeBtn).toBeDisabled();
    expect(writeBtn).toHaveAttribute("title", "未校验 · 请重新模拟");

    fireEvent.click(screen.getByText("模拟校验"));
    await waitFor(() => expect(screen.getByText("校验阻断")).toBeInTheDocument());
    expect(confirmCalls(calls)).toHaveLength(2);
  });

  it("0/负数/非有限输入显示可访问错误且零 confirm；修正后 body 与数量不漂", async () => {
    const calls = stubConfirm(confirmSimulateOkFixture);
    render(<ConfirmExecuteDialog plan={plan} open onOpenChange={() => {}} />, { wrapper });
    fireEvent.change(screen.getByLabelText("委托价"), { target: { value: "0" } });
    fireEvent.change(screen.getByLabelText("止损"), { target: { value: "-1" } });
    fireEvent.change(screen.getByLabelText("目标"), { target: { value: "1850" } });
    fireEvent.click(screen.getByRole("button", { name: "模拟校验" }));

    const alert = await screen.findByRole("alert", { name: "价格字段校验错误" });
    expect(alert).toHaveTextContent("委托价必须大于 0");
    expect(alert).toHaveTextContent("止损必须大于 0");
    expect(confirmCalls(calls)).toHaveLength(0);

    fireEvent.change(screen.getByLabelText("委托价"), { target: { value: "1700" } });
    fireEvent.change(screen.getByLabelText("止损"), { target: { value: "1600" } });
    fireEvent.change(screen.getByLabelText("目标"), { target: { value: "1850" } });
    fireEvent.click(screen.getByRole("button", { name: "模拟校验" }));
    await waitFor(() => expect(confirmCalls(calls)).toHaveLength(1));
    expect(confirmCalls(calls)[0]?.body).toEqual({
      simulate: true, execute: false, price: 1700, stop_loss_price: 1600, take_profit_price: 1850,
    });
    expect(screen.queryByRole("alert", { name: "价格字段校验错误" })).toBeNull();
  });

  it("空价格继续提交 null；关闭清理错误并保持零额外请求", async () => {
    const calls = stubConfirm(confirmSimulateOkFixture);
    const emptyPlan = { ...plan, plan_price: null, stop_loss_price: null, take_profit_price: null };
    const view = render(<ConfirmExecuteDialog plan={emptyPlan} open onOpenChange={() => {}} />, { wrapper });
    fireEvent.click(screen.getByRole("button", { name: "模拟校验" }));
    await waitFor(() => expect(confirmCalls(calls)).toHaveLength(1));
    expect(confirmCalls(calls)[0]?.body).toEqual({
      simulate: true, execute: false, price: null, stop_loss_price: null, take_profit_price: null,
    });

    fireEvent.change(screen.getByLabelText("委托价"), { target: { value: "-1" } });
    fireEvent.click(screen.getByRole("button", { name: "模拟校验" }));
    expect(await screen.findByRole("alert", { name: "价格字段校验错误" })).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "取消" }));
    view.rerender(<ConfirmExecuteDialog plan={emptyPlan} open={false} onOpenChange={() => {}} />);
    view.rerender(<ConfirmExecuteDialog plan={emptyPlan} open onOpenChange={() => {}} />);
    expect(screen.getByLabelText("委托价")).toHaveValue(-1);
    expect(screen.queryByRole("alert", { name: "价格字段校验错误" })).toBeNull();
    expect(confirmCalls(calls)).toHaveLength(1);
  });

  it("模拟失败后释放 pending，同对象人工重试只新增一次 POST", async () => {
    const calls = stubConfirm(confirmSimulateOkFixture, [500, 200]);
    render(<ConfirmExecuteDialog plan={plan} open onOpenChange={() => {}} />, { wrapper });
    const simulate = screen.getByRole("button", { name: "模拟校验" });
    fireEvent.click(simulate);
    await waitFor(() => expect(confirmCalls(calls)).toHaveLength(1));
    await waitFor(() => expect(simulate).toBeEnabled());
    fireEvent.click(simulate);
    await waitFor(() => expect(confirmCalls(calls)).toHaveLength(2));
    expect(await screen.findByText("校验通过")).toBeInTheDocument();
  });
});
