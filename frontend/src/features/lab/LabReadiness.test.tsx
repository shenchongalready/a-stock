import type { ReactNode } from "react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import {
  READINESS_PENDING_MAX_DURATION_MS,
  READINESS_PENDING_POLL_MS,
  readinessPendingPollDelay,
  useReportReadinessScan,
} from "@/api/hooks/readiness";
import { readinessFixture } from "@/api/msw/lab-fixtures";
import { reportReadinessSchema, type ReadinessRow } from "@/api/schemas/reportReadiness";
import { LabReadiness, readinessKeyLabel } from "./LabReadiness";

vi.mock("@/components/data/DataTable", () => ({
  DataTable: ({ columns, rows }: { columns: Array<{ key: string; render: (row: ReadinessRow) => ReactNode }>; rows: ReadinessRow[] }) => (
    <div>{rows.flatMap((row) => columns.map((column) => <div key={`${row.ts_code}-${column.key}`}>{column.render(row)}</div>))}</div>
  ),
}));

const pendingItem = {
  ts_code: "600519.SH",
  status: "pending" as const,
  grade: "PENDING",
  score: null,
  can_generate: false,
  blocking_count: 0,
  blocking_keys: [],
  warning_count: 0,
  warning_keys: [],
  recommended_action_keys: [],
  data_quality_summary: { pending_keys: ["factor_snapshot"] },
};

const pendingResponse = {
  target_count: 1,
  targets: ["600519.SH"],
  repair: false,
  summary: { count: 1, ready: 0, blocked: 0, with_actions: 0, grades: { PENDING: 1 } },
  items: [pendingItem],
  repaired: [],
};

const jsonResponse = (body: unknown) => new Response(JSON.stringify(body), {
  status: 200,
  headers: { "Content-Type": "application/json" },
});

function ReadinessStatusProbe({ pollMs }: { pollMs: number }) {
  const scan = useReportReadinessScan(undefined, pollMs);
  return <span>{scan.data?.items[0]?.status ?? "loading"}</span>;
}

describe("FE-HANDOFF-055B · readiness 摘要形", () => {
  afterEach(() => vi.unstubAllGlobals());

  it("解析新摘要形并剔除旧全文承重字段", () => {
    const parsed = reportReadinessSchema.parse(readinessFixture);
    expect(parsed.items[2]).toMatchObject({
      blocking_count: 1,
      blocking_keys: ["daily_quotes"],
      recommended_action_keys: ["sync_daily_quotes"],
    });
    expect(parsed.items[2]).not.toHaveProperty("blocking");
    expect(parsed.items[2]).not.toHaveProperty("data_quality");
  });

  it("兼容旧全文形并在边界归一成摘要", () => {
    const legacy = {
      target_count: 1,
      targets: ["600519.SH"],
      repair: true,
      summary: { count: 1, ready: 0, blocked: 1, with_actions: 1, grades: { C: 1 } },
      items: [{
        ts_code: "600519.SH",
        grade: "C",
        score: 0.54,
        can_generate: false,
        blocking: [{ key: "daily_quotes", reason: "旧全文原因" }],
        warnings: [{ key: "missing_factors", reason: "旧全文警告" }],
        recommended_actions: [{ action: "sync_daily_quotes", reason: "旧全文动作" }],
        data_quality: { summary: { fail: 1, missing_keys: ["daily_quotes"] }, items: [{ large: "payload" }] },
      }],
      repaired: [],
    };
    const parsed = reportReadinessSchema.parse(legacy);
    expect(parsed.items[0]).toMatchObject({
      blocking_count: 1,
      blocking_keys: ["daily_quotes"],
      warning_count: 1,
      warning_keys: ["missing_factors"],
      recommended_action_keys: ["sync_daily_quotes"],
      data_quality_summary: { fail: 1, missing_keys: ["daily_quotes"] },
    });
    expect(parsed.items[0]).not.toHaveProperty("data_quality");
  });

  it("列表把阻塞 key 映射中文，未知 key 原样显示", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => jsonResponse(readinessFixture)));
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(
      <QueryClientProvider client={client}>
        <LabReadiness />
      </QueryClientProvider>,
    );

    expect(await screen.findByText("日线行情")).toBeInTheDocument();
    expect(readinessKeyLabel("future_quality_key")).toBe("future_quality_key");
    client.clear();
  });

  it("pending 优先显示生成中并禁用 repair，不冒充可生成或零问题", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => jsonResponse({
      ...pendingResponse,
      items: [{
        ...pendingItem,
        can_generate: true,
        recommended_action_keys: ["sync_daily_quotes"],
      }],
    })));
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(
      <QueryClientProvider client={client}>
        <LabReadiness />
      </QueryClientProvider>,
    );

    expect(await screen.findByText("因子快照生成中")).toBeInTheDocument();
    expect(screen.queryByText("可生成")).not.toBeInTheDocument();
    expect(screen.queryByText("0 项阻塞 · 0 项警告")).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "修复" })).toBeDisabled();
    client.clear();
  });

  it("pending 按间隔重查并在 ready 后停止轮询", async () => {
    const readyResponse = {
      ...pendingResponse,
      summary: { count: 1, ready: 1, blocked: 0, with_actions: 0, grades: { A: 1 } },
      items: [{ ...pendingItem, status: "ready" as const, grade: "A", score: 0.92, can_generate: true }],
    };
    const fetchMock = vi.fn(async () => jsonResponse(fetchMock.mock.calls.length === 1 ? pendingResponse : readyResponse));
    vi.stubGlobal("fetch", fetchMock);
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(
      <QueryClientProvider client={client}>
        <ReadinessStatusProbe pollMs={10} />
      </QueryClientProvider>,
    );

    expect(await screen.findByText("pending")).toBeInTheDocument();
    await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(2));
    expect(await screen.findByText("ready")).toBeInTheDocument();
    await new Promise((resolve) => setTimeout(resolve, 40));
    expect(fetchMock).toHaveBeenCalledTimes(2);
    expect(READINESS_PENDING_POLL_MS).toBe(30_000);
    client.clear();
  });

  it("pending 退避为 30s→60s→120s 封顶，并在每档施加 ±20% 抖动", () => {
    const midpoint = { random: () => 0.5 };
    expect([0, 1, 2, 3].map((attempt) => readinessPendingPollDelay(attempt, midpoint))).toEqual([30_000, 60_000, 120_000, 120_000]);
    expect(readinessPendingPollDelay(0, { random: () => 0 })).toBe(24_000);
    expect(readinessPendingPollDelay(0, { random: () => 1 })).toBe(36_000);
  });

  it("pending 到时停轮并显示手动刷新，点击后重启当前轮询周期", async () => {
    const fetchMock = vi.fn(async () => jsonResponse(pendingResponse));
    vi.stubGlobal("fetch", fetchMock);
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(
      <QueryClientProvider client={client}>
        <LabReadiness pollingOptions={{ baseMs: 1_000, maxMs: 1_000, maxDurationMs: 25, random: () => 0.5 }} />
      </QueryClientProvider>,
    );

    expect(await screen.findByText("因子快照生成中")).toBeInTheDocument();
    expect(await screen.findByText(/快照仍在生成/)).toBeInTheDocument();
    expect(READINESS_PENDING_MAX_DURATION_MS).toBe(10 * 60_000);
    fireEvent.click(screen.getByRole("button", { name: "手动刷新" }));
    await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(2));
    client.clear();
  });
});
