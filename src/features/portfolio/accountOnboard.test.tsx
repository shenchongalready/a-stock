import { describe, it, expect, vi, afterEach } from "vitest";
import type { ReactNode } from "react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, fireEvent, waitFor } from "@testing-library/react";
import { CreateAccountDialog } from "./CreateAccountDialog";
import { CashFlowDialog } from "./CashFlowDialog";

/**
 * FE-F102 账户开通:①新建账户(必填 account_name/POST 真形/成功回调新 id)
 * ②入金出金(flow_type 中文真值域·出金 amount 负·必填校验)③写动作二拍确认(首点不发)。
 */
function wrapper({ children }: { children: ReactNode }) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } });
  return <QueryClientProvider client={qc}>{children}</QueryClientProvider>;
}

function stubFetch(responseBody: unknown = { id: 9001, account_name: "新账户" }) {
  const calls: { url: string; method: string; body: Record<string, unknown> }[] = [];
  vi.stubGlobal(
    "fetch",
    vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input instanceof Request ? input.url : input);
      calls.push({ url, method: init?.method ?? "GET", body: init?.body ? JSON.parse(String(init.body)) : {} });
      return new Response(JSON.stringify(responseBody), { status: 200, headers: { "Content-Type": "application/json" } });
    }),
  );
  return calls;
}

describe("CreateAccountDialog · FE-F102 ①", () => {
  afterEach(() => vi.unstubAllGlobals());

  it("account_name 空 → 创建禁用;填名后首点二拍确认不发、再点 POST 真形 + onCreated 新 id", async () => {
    const calls = stubFetch();
    const created: string[] = [];
    render(<CreateAccountDialog open onOpenChange={() => {}} onCreated={(id) => created.push(id)} />, { wrapper });
    const btn = screen.getByText("创建账户").closest("button")!;
    expect(btn).toBeDisabled();

    fireEvent.change(screen.getByPlaceholderText("如:主账户"), { target: { value: "我的实盘" } });
    fireEvent.click(screen.getByText("创建账户"));
    expect(calls.filter((c) => c.method === "POST")).toHaveLength(0); // 二拍:首点只进确认态
    fireEvent.click(screen.getByText("再点一次确认"));
    await waitFor(() => expect(calls.filter((c) => c.method === "POST")).toHaveLength(1), { timeout: 3000 });

    const post = calls.find((c) => c.method === "POST")!;
    expect(post.url).toContain("/investment-accounts");
    expect(post.body).toEqual({ account_name: "我的实盘" }); // 可选项未填不携带(后端默认)
    await waitFor(() => expect(created).toEqual(["9001"]));
  });

  it("FUNC-005 P2-03 坏响应(200 但缺 id):parseStrict 抛 → 弹窗不关、onCreated 不发,不假成功", async () => {
    const calls = stubFetch({ message: "ok" }); // 坏形:无 id(schema 必填)
    const created: string[] = [];
    const closed: boolean[] = [];
    render(<CreateAccountDialog open onOpenChange={(o) => closed.push(o)} onCreated={(id) => created.push(id)} />, { wrapper });

    fireEvent.change(screen.getByPlaceholderText("如:主账户"), { target: { value: "坏响应户" } });
    fireEvent.click(screen.getByText("创建账户"));
    fireEvent.click(screen.getByText("再点一次确认"));
    await waitFor(() => expect(calls.filter((c) => c.method === "POST")).toHaveLength(1), { timeout: 3000 });

    // mutation 落定后:onCreated 未达、onOpenChange(false) 未发生、表单仍在屏
    await waitFor(() => expect(screen.getByText("创建账户")).toBeInTheDocument());
    expect(created).toEqual([]);
    expect(closed).not.toContain(false);
  });
});

describe("CashFlowDialog · FE-F102 ②", () => {
  afterEach(() => vi.unstubAllGlobals());

  it("出金 5000 → POST body {flow_type:出金, amount:-5000, flow_date};金额/日期缺 → 禁用", async () => {
    const calls = stubFetch();
    render(<CashFlowDialog accountId="1" open onOpenChange={() => {}} />, { wrapper });
    const btn = screen.getByText("记一笔").closest("button")!;
    expect(btn).toBeDisabled();

    fireEvent.change(screen.getByLabelText("流水方向"), { target: { value: "出金" } });
    fireEvent.change(screen.getByLabelText(/金额/), { target: { value: "5000" } });
    fireEvent.change(screen.getByLabelText(/日期/), { target: { value: "2026-07-17" } });
    fireEvent.click(screen.getByText("记一笔"));
    fireEvent.click(screen.getByText("再点一次确认"));
    await waitFor(() => expect(calls.filter((c) => c.method === "POST")).toHaveLength(1), { timeout: 3000 });

    const post = calls.find((c) => c.method === "POST")!;
    expect(post.url).toContain("/investment-accounts/1/cash-flows");
    expect(post.body).toEqual({ flow_type: "出金", flow_date: "2026-07-17", amount: -5000 });
  });

  it("入金 8000 → amount 正值", async () => {
    const calls = stubFetch();
    render(<CashFlowDialog accountId="1" open onOpenChange={() => {}} />, { wrapper });
    fireEvent.change(screen.getByLabelText(/金额/), { target: { value: "8000" } });
    fireEvent.change(screen.getByLabelText(/日期/), { target: { value: "2026-07-17" } });
    fireEvent.click(screen.getByText("记一笔"));
    fireEvent.click(screen.getByText("再点一次确认"));
    await waitFor(() => expect(calls.filter((c) => c.method === "POST")).toHaveLength(1), { timeout: 3000 });
    expect(calls.find((c) => c.method === "POST")!.body).toEqual({ flow_type: "入金", flow_date: "2026-07-17", amount: 8000 });
  });

  it("FUNC-005 P2-01 记流水成功 → invalidate 走 isTradeAffectedQuery predicate(portfolio 根命中·无关键不失效)", async () => {
    const calls = stubFetch();
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } });
    const spy = vi.spyOn(qc, "invalidateQueries");
    const wrap = ({ children }: { children: ReactNode }) => <QueryClientProvider client={qc}>{children}</QueryClientProvider>;
    render(<CashFlowDialog accountId="1" open onOpenChange={() => {}} />, { wrapper: wrap });

    fireEvent.change(screen.getByLabelText(/金额/), { target: { value: "100" } });
    fireEvent.change(screen.getByLabelText(/日期/), { target: { value: "2026-07-17" } });
    fireEvent.click(screen.getByText("记一笔"));
    fireEvent.click(screen.getByText("再点一次确认"));
    await waitFor(() => expect(calls.filter((c) => c.method === "POST")).toHaveLength(1), { timeout: 3000 });

    await waitFor(() => expect(spy).toHaveBeenCalled());
    const arg = spy.mock.calls[0][0] as { predicate?: (q: { queryKey: readonly unknown[] }) => boolean };
    expect(arg.predicate).toBeTypeOf("function");
    // 入金/出金改现金 → 组合派生分析(估值/风险/归因)全在失效面;无关域不误伤。
    expect(arg.predicate!({ queryKey: ["portfolio", "valuation"] })).toBe(true);
    expect(arg.predicate!({ queryKey: ["investment-accounts", "positions"] })).toBe(true);
    expect(arg.predicate!({ queryKey: ["account", "overview"] })).toBe(true);
    expect(arg.predicate!({ queryKey: ["news"] })).toBe(false);
  });
});
