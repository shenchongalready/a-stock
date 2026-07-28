import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { MemoryRouter, useLocation } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";
import { tradePlanPageSchema, type TradePlan } from "@/api/schemas/decision";
import { DecisionCards } from "./DecisionCards";

vi.mock("./DecisionCard", () => ({
  DecisionCard: ({ plan }: { plan: TradePlan }) => <div data-testid="plan-card">{plan.stock_name}</div>,
}));

const plans = Array.from({ length: 51 }, (_, index) => ({
  id: index + 1,
  ts_code: `${String(index + 1).padStart(6, "0")}.SH`,
  stock_name: `计划 ${index + 1}`,
  direction: "BUY",
  status: "DRAFT",
  filled_shares: 0,
  fill_count: 0,
  simulated_pnl: null,
  simulated_return_ratio: null,
  citations: [],
}));

function LocationProbe() {
  const location = useLocation();
  return <output aria-label="当前地址">{location.pathname}{location.search}</output>;
}

function renderCards(initialEntry = "/decision") {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <MemoryRouter initialEntries={[initialEntry]}>
      <QueryClientProvider client={client}>
        <LocationProbe />
        <DecisionCards />
      </QueryClientProvider>
    </MemoryRouter>,
  );
}

function pageResponse(url: string) {
  const params = new URL(url).searchParams;
  const status = params.get("status");
  const limit = Number(params.get("limit"));
  const offset = Number(params.get("offset"));
  const filtered = status ? plans.filter((plan) => plan.status === status) : plans;
  return { rows: filtered.slice(offset, offset + limit), total: filtered.length, limit, offset };
}

describe("DecisionCards · 真分页信封与 URL 可达", () => {
  afterEach(() => {
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
  });

  it("缺 total/limit/offset 的数组化或残缺响应不能冒充分页信封", () => {
    expect(tradePlanPageSchema.safeParse(plans).success).toBe(false);
    expect(tradePlanPageSchema.safeParse({ rows: [], total: 0 }).success).toBe(false);
    expect(tradePlanPageSchema.safeParse({ rows: [], total: 0, limit: 50, offset: 0 }).success).toBe(true);
  });

  it("51 条只渲当前 50；下一页/刷新恢复/筛选均由 plan_page + plan_status 驱动", async () => {
    const requests: string[] = [];
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input instanceof Request ? input.url : input);
      requests.push(url);
      return new Response(JSON.stringify(pageResponse(url)), { status: 200, headers: { "Content-Type": "application/json" } });
    }));
    const first = renderCards();

    await waitFor(() => expect(screen.getAllByTestId("plan-card")).toHaveLength(50));
    expect(screen.getByText("1–50 / 共 51 条")).toBeInTheDocument();
    const statusSelect = screen.getByLabelText("决策卡状态筛选");
    const labels = ["草稿", "生效中", "部分成交", "已成交", "已过期", "已放弃"];
    const values = ["DRAFT", "ACTIVE", "QUEUED", "FILLED", "EXPIRED", "ABANDONED"];
    labels.forEach((label, index) => {
      expect(within(statusSelect).getByRole("option", { name: label })).toHaveValue(values[index]);
    });
    fireEvent.click(screen.getByRole("button", { name: "下一页" }));
    expect(await screen.findByText("计划 51")).toBeInTheDocument();
    expect(screen.getAllByTestId("plan-card")).toHaveLength(1);
    expect(screen.getByLabelText("当前地址")).toHaveTextContent("plan_page=2");
    expect(requests.some((url) => url.includes("limit=50") && url.includes("offset=50"))).toBe(true);
    first.unmount();

    renderCards("/decision?plan_status=DRAFT&plan_page=2");
    expect(await screen.findByText("计划 51")).toBeInTheDocument();
    expect(screen.getByLabelText("决策卡状态筛选")).toHaveValue("DRAFT");
    fireEvent.change(screen.getByLabelText("决策卡状态筛选"), { target: { value: "ACTIVE" } });
    expect(await screen.findByText("当前筛选暂无决策卡")).toBeInTheDocument();
    expect(screen.getByText("没有 生效中状态的计划")).toBeInTheDocument();
    expect(screen.getByLabelText("当前地址")).toHaveTextContent("plan_status=ACTIVE");
    expect(screen.getByLabelText("当前地址")).not.toHaveTextContent("plan_page");
    expect(requests.some((url) => url.includes("status=ACTIVE") && url.includes("offset=0"))).toBe(true);
  });

  it("筛选切换中止旧分页请求，只让新 query 落地", async () => {
    let oldSignal: AbortSignal | undefined;
    vi.stubGlobal("fetch", vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input instanceof Request ? input.url : input);
      if (!url.includes("status=")) {
        oldSignal = init?.signal ?? undefined;
        return new Promise<Response>((_resolve, reject) => {
          oldSignal?.addEventListener("abort", () => reject(new DOMException("aborted", "AbortError")), { once: true });
        });
      }
      return Promise.resolve(new Response(JSON.stringify(pageResponse(url)), { status: 200, headers: { "Content-Type": "application/json" } }));
    }));
    renderCards();
    await waitFor(() => expect(oldSignal).toBeDefined());

    fireEvent.change(screen.getByLabelText("决策卡状态筛选"), { target: { value: "DRAFT" } });

    await waitFor(() => expect(oldSignal?.aborted).toBe(true));
    await waitFor(() => expect(screen.getAllByTestId("plan-card")).toHaveLength(50));
    expect(screen.getByLabelText("当前地址")).toHaveTextContent("plan_status=DRAFT");
  });

  it("URL 页码越界按 total 归一到末页，不保留不可达空页", async () => {
    const requests: string[] = [];
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input instanceof Request ? input.url : input);
      requests.push(url);
      return new Response(JSON.stringify(pageResponse(url)), { status: 200, headers: { "Content-Type": "application/json" } });
    }));
    renderCards("/decision?plan_page=9");

    expect(await screen.findByText("计划 51")).toBeInTheDocument();
    expect(screen.getByLabelText("当前地址")).toHaveTextContent("plan_page=2");
    expect(requests.some((url) => url.includes("offset=400"))).toBe(true);
    expect(requests.some((url) => url.includes("offset=50"))).toBe(true);
  });
});
