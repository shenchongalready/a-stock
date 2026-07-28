import type { ReactNode } from "react";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter, useLocation, useNavigate } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";
import { alertRulePageSchema } from "@/api/schemas/decision";
import { DecisionAlerts } from "./DecisionAlerts";
import { DecisionSummary } from "./DecisionSummary";

vi.mock("@/components/data/DataTable", () => ({
  DataTable: ({ rows, columns }: {
    rows: Array<{ id?: string | number | null; stock_name?: string | null }>;
    columns: Array<{ key: string; render: (row: never) => ReactNode }>;
  }) => (
    <div data-testid="alert-table" data-row-count={rows.length}>
      {rows.map((row) => (
        <div key={String(row.id)}>
          {rows.length <= 4
            ? columns.map((column) => <span key={column.key}>{column.render(row as never)}</span>)
            : <span>{row.stock_name}</span>}
        </div>
      ))}
    </div>
  ),
}));

const rules = Array.from({ length: 51 }, (_, index) => ({
  id: index + 1,
  ts_code: `${String(index + 1).padStart(6, "0")}.SH`,
  stock_name: `规则 ${index + 1}`,
  rule_type: "PRICE_REACH_BUY",
  comparator: "LTE",
  threshold_value: 10 + index,
  status: index === 0 || index === 50 ? "TRIGGERED" : "ACTIVE",
  cooldown_seconds: 3600,
  last_eval_price: 11 + index,
  last_distance: 0.01,
  last_distance_unit: "relative_ratio",
  last_distance_pct: 0.01,
  evaluation_status: "WIRED",
}));

const invalidPageNumbers = [
  ["null", null],
  ["empty string", ""],
  ["true", true],
  ["false", false],
  ["numeric string", "50"],
  ["negative", -1],
  ["decimal", 1.5],
] as const;
const strictPageNumberCases = (["total", "limit", "offset"] as const).flatMap((field) =>
  invalidPageNumbers.map(([kind, value]) => ({ field, kind, value })),
);

function alertPage(url: string) {
  const params = new URL(url).searchParams;
  const limit = Number(params.get("limit"));
  const offset = Number(params.get("offset"));
  return { rows: rules.slice(offset, offset + limit), total: rules.length, limit, offset, price_basis: "INTRADAY_1M" };
}

function LocationControls() {
  const location = useLocation();
  const navigate = useNavigate();
  return (
    <div>
      <output aria-label="当前地址">{location.pathname}{location.search}</output>
      <button type="button" onClick={() => navigate(-1)}>浏览器后退</button>
      <button type="button" onClick={() => navigate(1)}>浏览器前进</button>
    </div>
  );
}

function renderAlerts(initialEntry = "/decision") {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } });
  return render(
    <MemoryRouter initialEntries={[initialEntry]}>
      <QueryClientProvider client={client}>
        <LocationControls />
        <DecisionSummary />
        <DecisionAlerts />
      </QueryClientProvider>
    </MemoryRouter>,
  );
}

function json(data: unknown) {
  return new Response(JSON.stringify(data), { status: 200, headers: { "Content-Type": "application/json" } });
}

describe("DecisionAlerts · K-15 真分页信封", () => {
  afterEach(() => {
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
    Reflect.deleteProperty(navigator, "clipboard");
  });

  it("四态、接线状态与规则类型只在展示层中文化", async () => {
    const localizedRows = [
      { ...rules[0], id: 201, rule_type: "PRICE_REACH_BUY", status: "ACTIVE", evaluation_status: "WIRED" },
      { ...rules[0], id: 202, rule_type: "STOP_LOSS", status: "PAUSED", evaluation_status: "MODELED_NOT_WIRED" },
      { ...rules[0], id: 203, rule_type: "TAKE_PROFIT", status: "TRIGGERED", evaluation_status: "WIRED" },
      { ...rules[0], id: 204, rule_type: "MAJOR_NEGATIVE_EVENT", status: "EXPIRED", evaluation_status: "MODELED_NOT_WIRED" },
    ];
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
      const path = new URL(String(input instanceof Request ? input.url : input)).pathname;
      if (path.endsWith("/alert-rules")) return json({ rows: localizedRows, total: 4, limit: 50, offset: 0, price_basis: "INTRADAY_1M" });
      if (path.endsWith("/trade-plans")) return json({ rows: [], total: 0, limit: 50, offset: 0 });
      if (path.endsWith("/decision-journal")) return json({ summary: { total_realized_pnl: null }, by_symbol: [], recent: [] });
      throw new Error(`unexpected request:${path}`);
    }));

    renderAlerts();
    await waitFor(() => expect(screen.getByTestId("alert-table")).toHaveAttribute("data-row-count", "4"));
    for (const label of ["监控中", "已暂停", "已触发", "已过期", "到达买入价", "止损", "止盈", "重大负面事件"]) {
      expect(screen.getByText(label)).toBeInTheDocument();
    }
    expect(screen.getAllByText("已接入")).toHaveLength(2);
    expect(screen.getAllByText("已建模未接入")).toHaveLength(2);
    for (const raw of ["ACTIVE", "PAUSED", "TRIGGERED", "EXPIRED", "WIRED", "MODELED_NOT_WIRED"]) {
      expect(screen.queryByText(raw)).toBeNull();
    }
  });

  it("未知规则、状态和接线值保留原文及 title", async () => {
    const unknown = {
      ...rules[0],
      id: 301,
      rule_type: "FUTURE_RULE",
      status: "FUTURE_STATUS",
      evaluation_status: "FUTURE_WIRE",
    };
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
      const path = new URL(String(input instanceof Request ? input.url : input)).pathname;
      if (path.endsWith("/alert-rules")) return json({ rows: [unknown], total: 1, limit: 50, offset: 0, price_basis: "INTRADAY_1M" });
      if (path.endsWith("/trade-plans")) return json({ rows: [], total: 0, limit: 50, offset: 0 });
      if (path.endsWith("/decision-journal")) return json({ summary: { total_realized_pnl: null }, by_symbol: [], recent: [] });
      throw new Error(`unexpected request:${path}`);
    }));

    renderAlerts();
    await waitFor(() => expect(screen.getByTestId("alert-table")).toHaveAttribute("data-row-count", "1"));
    for (const raw of ["FUTURE_RULE", "FUTURE_STATUS", "FUTURE_WIRE"]) {
      expect(screen.getByText(raw)).toHaveAttribute("title", raw);
    }
  });

  it("strict schema 拒绝数组、残缺和额外顶层键", () => {
    const valid = { rows: [], total: 0, limit: 50, offset: 0, price_basis: "INTRADAY_1M" };
    expect(alertRulePageSchema.safeParse(rules).success).toBe(false);
    expect(alertRulePageSchema.safeParse({ rows: [], total: 0, limit: 50, offset: 0 }).success).toBe(false);
    expect(alertRulePageSchema.safeParse({ ...valid, items: [] }).success).toBe(false);
    expect(alertRulePageSchema.safeParse(valid).success).toBe(true);
  });

  it.each(strictPageNumberCases)("strict schema 拒绝 $field=$kind", ({ field, value }) => {
    const valid = { rows: [], total: 0, limit: 50, offset: 0, price_basis: "INTRADAY_1M" };
    expect(alertRulePageSchema.safeParse({ ...valid, [field]: value }).success).toBe(false);
  });

  it("51 条按 50/1 两页；摘要取 total、本页触发明示；URL/刷新/复制/前进后退可达且只一条共享 GET", async () => {
    const requests: string[] = [];
    const writeText = vi.fn().mockResolvedValue(undefined);
    Object.defineProperty(navigator, "clipboard", { configurable: true, value: { writeText } });
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input instanceof Request ? input.url : input);
      requests.push(url);
      const path = new URL(url).pathname;
      if (path.endsWith("/alert-rules")) return json(alertPage(url));
      if (path.endsWith("/trade-plans")) return json({ rows: [], total: 73, limit: 50, offset: 0 });
      if (path.endsWith("/decision-journal")) return json({ summary: { total_plans: 9, total_realized_pnl: null }, by_symbol: [], recent: [] });
      throw new Error(`unexpected request:${url}`);
    }));

    renderAlerts();
    await waitFor(() => expect(screen.getByTestId("alert-table")).toHaveAttribute("data-row-count", "50"));
    expect(screen.getByText("1–50 / 共 51 条")).toBeInTheDocument();
    const summary = screen.getAllByText("预警规则")[0]!.parentElement!;
    expect(summary.textContent).toContain("51");
    expect(summary.textContent).toContain("本页触发 1 条");
    expect(requests.filter((url) => new URL(url).pathname.endsWith("/alert-rules"))).toHaveLength(1);

    fireEvent.click(screen.getByRole("button", { name: "下一页" }));
    await waitFor(() => expect(screen.getByTestId("alert-table")).toHaveAttribute("data-row-count", "1"));
    expect(screen.getByText("51–51 / 共 51 条")).toBeInTheDocument();
    expect(screen.getByLabelText("当前地址")).toHaveTextContent("alert_page=2");
    expect(summary.textContent).toContain("本页触发 1 条");
    const secondRequest = requests.find((url) => new URL(url).searchParams.get("offset") === "50");
    expect(secondRequest).toBeDefined();
    expect(new URL(secondRequest!).searchParams.get("limit")).toBe("50");

    fireEvent.click(screen.getByRole("button", { name: "浏览器后退" }));
    await waitFor(() => expect(screen.getByTestId("alert-table")).toHaveAttribute("data-row-count", "50"));
    expect(screen.getByLabelText("当前地址")).not.toHaveTextContent("alert_page");
    fireEvent.click(screen.getByRole("button", { name: "浏览器前进" }));
    await waitFor(() => expect(screen.getByTestId("alert-table")).toHaveAttribute("data-row-count", "1"));
    expect(screen.getByLabelText("当前地址")).toHaveTextContent("alert_page=2");

    const beforeRefresh = requests.filter((url) => new URL(url).pathname.endsWith("/alert-rules")).length;
    fireEvent.click(screen.getByRole("button", { name: "刷新" }));
    await waitFor(() => expect(requests.filter((url) => new URL(url).pathname.endsWith("/alert-rules"))).toHaveLength(beforeRefresh + 1));

    fireEvent.click(screen.getByRole("button", { name: "复制 URL" }));
    await waitFor(() => expect(writeText).toHaveBeenCalledTimes(1));
    expect(writeText.mock.calls[0]?.[0]).toContain("/decision?alert_page=2");
  });

  it("翻到第二页后浏览器后退会取消旧请求，旧页不得覆盖已恢复的第一页", async () => {
    let secondSignal: AbortSignal | undefined;
    vi.stubGlobal("fetch", vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input instanceof Request ? input.url : input);
      const path = new URL(url).pathname;
      if (path.endsWith("/trade-plans")) return Promise.resolve(json({ rows: [], total: 0, limit: 50, offset: 0 }));
      if (path.endsWith("/decision-journal")) return Promise.resolve(json({ summary: { total_realized_pnl: null }, by_symbol: [], recent: [] }));
      if (!path.endsWith("/alert-rules")) throw new Error(`unexpected request:${url}`);
      if (new URL(url).searchParams.get("offset") !== "50") return Promise.resolve(json(alertPage(url)));
      secondSignal = init?.signal ?? undefined;
      return new Promise<Response>((_resolve, reject) => {
        secondSignal?.addEventListener("abort", () => reject(new DOMException("aborted", "AbortError")), { once: true });
      });
    }));

    renderAlerts();
    await waitFor(() => expect(screen.getByTestId("alert-table")).toHaveAttribute("data-row-count", "50"));
    fireEvent.click(screen.getByRole("button", { name: "下一页" }));
    await waitFor(() => expect(secondSignal).toBeDefined());
    fireEvent.click(screen.getByRole("button", { name: "浏览器后退" }));

    await waitFor(() => expect(secondSignal?.aborted).toBe(true));
    expect(screen.getByTestId("alert-table")).toHaveAttribute("data-row-count", "50");
    expect(screen.getByLabelText("当前地址")).not.toHaveTextContent("alert_page");
  });

  it("total 缩小时把越界 alert_page 归一到真实末页", async () => {
    const requests: string[] = [];
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input instanceof Request ? input.url : input);
      requests.push(url);
      const path = new URL(url).pathname;
      if (path.endsWith("/alert-rules")) return json(alertPage(url));
      if (path.endsWith("/trade-plans")) return json({ rows: [], total: 0, limit: 50, offset: 0 });
      if (path.endsWith("/decision-journal")) return json({ summary: { total_realized_pnl: null }, by_symbol: [], recent: [] });
      throw new Error(`unexpected request:${url}`);
    }));

    renderAlerts("/decision?alert_page=9");
    await waitFor(() => expect(screen.getByLabelText("当前地址")).toHaveTextContent("alert_page=2"));
    await waitFor(() => expect(screen.getByTestId("alert-table")).toHaveAttribute("data-row-count", "1"));
    expect(requests.some((url) => new URL(url).searchParams.get("offset") === "400")).toBe(true);
    expect(requests.some((url) => new URL(url).searchParams.get("offset") === "50")).toBe(true);
  });
});
