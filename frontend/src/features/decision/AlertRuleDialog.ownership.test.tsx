import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { AlertRule } from "@/api/schemas/decision";
import { deferred } from "@/test/asyncScenario";
import { AlertRuleDialog } from "./AlertRuleDialog";

vi.mock("sonner", () => ({ toast: { success: vi.fn(), error: vi.fn() } }));

const ruleA: AlertRule = {
  id: 11, ts_code: "600519.SH", stock_name: "规则 A", rule_type: "STOP_LOSS", comparator: "LTE",
  threshold_value: 1600, cooldown_seconds: 3600, valid_until: null, status: "ACTIVE", last_distance: null, last_distance_unit: "relative_ratio",
};
const ruleB: AlertRule = {
  id: 22, ts_code: "300750.SZ", stock_name: "规则 B", rule_type: "TAKE_PROFIT", comparator: "GTE",
  threshold_value: 220, cooldown_seconds: 3600, valid_until: null, status: "ACTIVE", last_distance: null, last_distance_unit: "relative_ratio",
};

const distanceFields = { last_distance: null, last_distance_unit: "relative_ratio" as const, last_distance_pct: null };

function json(data: unknown, status = 200) {
  return new Response(JSON.stringify(data), { status, headers: { "Content-Type": "application/json" } });
}

function renderDialog(rule: AlertRule | undefined, open: boolean, onOpenChange: (open: boolean) => void, client: QueryClient) {
  return (
    <QueryClientProvider client={client}>
      <AlertRuleDialog rule={rule} open={open} onOpenChange={onOpenChange} />
    </QueryClientProvider>
  );
}

describe("AlertRuleDialog · 编辑器 generation/request 归属", () => {
  afterEach(() => vi.unstubAllGlobals());

  it("新建 button/form 同 tick 双触发只一 POST、只关闭一次", async () => {
    const pending = deferred<Response>();
    const posts: string[] = [];
    vi.stubGlobal("fetch", vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input instanceof Request ? input.url : input);
      if (url.includes("/alert-rules") && init?.method === "POST") {
        posts.push(String(init.body));
        return pending.promise;
      }
      throw new Error(`unexpected request:${url}`);
    }));
    const client = new QueryClient({ defaultOptions: { mutations: { retry: false }, queries: { retry: false } } });
    const onOpenChange = vi.fn();
    render(renderDialog(undefined, true, onOpenChange, client));
    fireEvent.change(screen.getByLabelText("股票代码"), { target: { value: "600519.SH" } });
    const form = document.querySelector("form")!;
    act(() => {
      fireEvent.click(screen.getByRole("button", { name: "确认创建" }));
      fireEvent.submit(form);
    });
    await waitFor(() => expect(posts).toHaveLength(1));
    await act(async () => {
      pending.resolve(json({ id: 31, ts_code: "600519.SH", stock_name: null, rule_type: "PRICE_REACH_BUY", comparator: "LTE", threshold_value: null, cooldown_seconds: 3600, valid_until: null, status: "ACTIVE", ...distanceFields }));
    });
    await waitFor(() => expect(onOpenChange).toHaveBeenCalledTimes(1));
    expect(onOpenChange).toHaveBeenCalledWith(false);
  });

  it.each(["success", "failure"] as const)("A create 迟到 %s 不复用/关闭/清空/锁住 B，B 只由自身 Promise 结算", async (outcome) => {
    const pendingA = deferred<Response>();
    const pendingB = deferred<Response>();
    const postBodies: Array<{ ts_code: string; stock_name: string | null }> = [];
    vi.stubGlobal("fetch", vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input instanceof Request ? input.url : input);
      if (!url.includes("/alert-rules") || init?.method !== "POST") throw new Error(`unexpected request:${url}`);
      const body = JSON.parse(String(init.body)) as { ts_code: string; stock_name: string | null };
      postBodies.push(body);
      return body.ts_code === "600519.SH" ? pendingA.promise : pendingB.promise;
    }));
    const client = new QueryClient({ defaultOptions: { mutations: { retry: false }, queries: { retry: false } } });
    const onOpenChange = vi.fn();
    const view = render(renderDialog(undefined, true, onOpenChange, client));
    fireEvent.change(screen.getByLabelText("股票代码"), { target: { value: "600519.SH" } });
    fireEvent.change(screen.getByLabelText("股票名称(可空)"), { target: { value: "新建 A" } });
    fireEvent.click(screen.getByRole("button", { name: "确认创建" }));
    await waitFor(() => expect(postBodies.map((body) => body.ts_code)).toEqual(["600519.SH"]));

    view.rerender(renderDialog(undefined, false, onOpenChange, client));
    view.rerender(renderDialog(undefined, true, onOpenChange, client));
    expect(screen.getByRole("button", { name: "确认创建" })).toBeEnabled();
    fireEvent.change(screen.getByLabelText("股票代码"), { target: { value: "300750.SZ" } });
    fireEvent.change(screen.getByLabelText("股票名称(可空)"), { target: { value: "新建 B" } });
    fireEvent.click(screen.getByRole("button", { name: "确认创建" }));
    await waitFor(() => expect(postBodies.map((body) => body.ts_code)).toEqual(["600519.SH", "300750.SZ"]));
    expect(postBodies).toEqual([
      expect.objectContaining({ ts_code: "600519.SH", stock_name: "新建 A" }),
      expect.objectContaining({ ts_code: "300750.SZ", stock_name: "新建 B" }),
    ]);

    await act(async () => {
      pendingA.resolve(outcome === "success"
        ? json({ id: 41, ...postBodies[0], rule_type: "PRICE_REACH_BUY", comparator: "LTE", threshold_value: null, cooldown_seconds: 3600, valid_until: null, status: "ACTIVE", ...distanceFields })
        : json({ detail: "A create failed" }, 500));
    });
    expect(onOpenChange).not.toHaveBeenCalled();
    expect(screen.getByLabelText("股票代码")).toHaveValue("300750.SZ");
    expect(screen.getByLabelText("股票名称(可空)")).toHaveValue("新建 B");
    expect(screen.queryByText("创建预警规则失败")).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "提交中…" })).toBeDisabled();

    await act(async () => {
      pendingB.resolve(json({ id: 42, ...postBodies[1], rule_type: "PRICE_REACH_BUY", comparator: "LTE", threshold_value: null, cooldown_seconds: 3600, valid_until: null, status: "ACTIVE", ...distanceFields }));
    });
    await waitFor(() => expect(onOpenChange).toHaveBeenCalledTimes(1));
    expect(onOpenChange).toHaveBeenCalledWith(false);
    expect(postBodies.map((body) => body.ts_code)).toEqual(["600519.SH", "300750.SZ"]);
  });

  it.each(["success", "failure"] as const)("A update 迟到 %s 不关闭/清空/锁住 B，B 精确 PATCH 自身 ID", async (outcome) => {
    const pendingA = deferred<Response>();
    const pendingB = deferred<Response>();
    const patchIds: string[] = [];
    vi.stubGlobal("fetch", vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input instanceof Request ? input.url : input);
      if (init?.method !== "PATCH") throw new Error(`unexpected request:${url}`);
      const id = new URL(url).pathname.split("/").at(-1)!;
      patchIds.push(id);
      return id === "11" ? pendingA.promise : pendingB.promise;
    }));
    const client = new QueryClient({ defaultOptions: { mutations: { retry: false }, queries: { retry: false } } });
    const onOpenChange = vi.fn();
    const view = render(renderDialog(ruleA, true, onOpenChange, client));
    fireEvent.change(screen.getByLabelText("阈值(事件型可空)"), { target: { value: "1550" } });
    fireEvent.click(screen.getByRole("button", { name: "确认保存" }));
    await waitFor(() => expect(patchIds).toEqual(["11"]));

    view.rerender(renderDialog(ruleA, false, onOpenChange, client));
    view.rerender(renderDialog(ruleB, true, onOpenChange, client));
    expect(screen.getByText("编辑预警 · 规则 B")).toBeInTheDocument();
    expect(screen.getByLabelText("阈值(事件型可空)")).toHaveValue(220);
    expect(screen.getByRole("button", { name: "确认保存" })).toBeEnabled();
    fireEvent.change(screen.getByLabelText("阈值(事件型可空)"), { target: { value: "225" } });
    fireEvent.click(screen.getByRole("button", { name: "确认保存" }));
    await waitFor(() => expect(patchIds).toEqual(["11", "22"]));

    await act(async () => {
      pendingA.resolve(outcome === "success" ? json({ ...ruleA, threshold_value: 1550 }) : json({ detail: "A failed" }, 500));
    });
    expect(onOpenChange).not.toHaveBeenCalled();
    expect(screen.getByText("编辑预警 · 规则 B")).toBeInTheDocument();
    expect(screen.getByLabelText("阈值(事件型可空)")).toHaveValue(225);
    expect(screen.getByRole("button", { name: "提交中…" })).toBeDisabled();

    pendingB.resolve(json({ ...ruleB, threshold_value: 225 }));
    await waitFor(() => expect(onOpenChange).toHaveBeenCalledTimes(1));
    expect(onOpenChange).toHaveBeenCalledWith(false);
    expect(patchIds).toEqual(["11", "22"]);
  });
});
