import type { ReactNode } from "react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import {
  backtestDispatchFixture,
  backtestRunFixture,
  backtestRunsListFixture,
  backtestTaskDoneFixture,
  backtestTaskRunningFixture,
} from "@/api/msw/lab-fixtures";
import { LabBacktest } from "./LabBacktest";

vi.mock("@/components/charts/SuperChartLazy", () => ({
  SuperChart: ({ line }: { line?: unknown[] }) => <div data-testid="backtest-chart">{line?.length ?? 0}</div>,
}));

function wrapper({ children }: { children: ReactNode }) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } });
  return <QueryClientProvider client={client}>{children}</QueryClientProvider>;
}

describe("LabBacktest · 真实异步回测链", () => {
  afterEach(() => vi.unstubAllGlobals());

  it("必填标的后只派发一次，轮询 task 再从嵌套 run 渲结果", async () => {
    let taskPolls = 0;
    let historyGets = 0;
    let detailGets = 0;
    let dispatchBody: unknown;
    const taskUrls: string[] = [];
    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input instanceof Request ? input.url : input);
      if (url.includes("/quant/backtest/runs/6201")) {
        detailGets += 1;
        return new Response(JSON.stringify(backtestRunFixture), { status: 200, headers: { "Content-Type": "application/json" } });
      }
      if (url.includes("/tasks/6201")) {
        taskPolls += 1;
        taskUrls.push(url);
        const result = taskPolls === 1 ? backtestTaskRunningFixture : backtestTaskDoneFixture;
        return new Response(JSON.stringify(result), { status: 200, headers: { "Content-Type": "application/json" } });
      }
      if (url.includes("/quant/backtest/runs") && init?.method === "POST") {
        dispatchBody = JSON.parse(String(init.body));
        return new Response(JSON.stringify(backtestDispatchFixture), { status: 200, headers: { "Content-Type": "application/json" } });
      }
      if (url.includes("/quant/backtest/runs")) {
        historyGets += 1;
        return new Response(JSON.stringify(backtestRunsListFixture), { status: 200, headers: { "Content-Type": "application/json" } });
      }
      throw new Error(`unexpected request: ${url}`);
    });
    vi.stubGlobal("fetch", fetchMock);

    const view = render(<LabBacktest pollMs={10} />, { wrapper });
    await waitFor(() => expect(historyGets).toBe(1));
    const dispatchButton = screen.getByRole("button", { name: "发起回测" });
    expect(dispatchButton).toBeDisabled();

    fireEvent.change(screen.getByLabelText("标的代码"), { target: { value: "600519.sh, 000001.SZ, 600519.SH" } });
    expect(dispatchButton).toBeEnabled();
    fireEvent.click(dispatchButton);

    await waitFor(() => expect(screen.getByText("策略净值曲线")).toBeInTheDocument());
    expect(screen.getByText("Walk-Forward 滚动窗口一致性")).toBeInTheDocument();
    expect(screen.queryByText("回测读取失败")).not.toBeInTheDocument();
    await waitFor(() => expect(historyGets).toBe(2));
    expect(dispatchBody).toEqual({ strategy: "ma_cross_long_only", ts_codes: ["600519.SH", "000001.SZ"] });
    expect(taskPolls).toBeGreaterThanOrEqual(2);
    expect(taskUrls.every((url) => new URL(url, "http://localhost").pathname.endsWith("/tasks/6201"))).toBe(true);
    expect(detailGets).toBe(1);
    expect(screen.getByTestId("backtest-chart")).toHaveTextContent("6");
    expect(
      fetchMock.mock.calls.filter(([, init]) => init?.method === "POST" && String(init.body).includes("ts_codes")),
    ).toHaveLength(1);
    view.rerender(<LabBacktest pollMs={10} />);
    await new Promise((resolve) => setTimeout(resolve, 30));
    expect(historyGets).toBe(2);
    expect(detailGets).toBe(1);
  });
});
