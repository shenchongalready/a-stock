import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { afterEach, describe, expect, it, vi } from "vitest";
import {
  coverageRefreshDispatchFixture,
  coverageRefreshTaskDoneFixture,
  coverageRefreshTaskRunningFixture,
  dataSyncCoverageEmptyFixture,
  dataSyncCoverageFixture,
  dataSyncStrategyFixture,
  dataSyncStrategyNullAuditFixture,
} from "@/api/msw/ops-fixtures";
import { TimeoutError } from "@/api/client";
import { coverageSnapshotResponseSchema } from "@/api/schemas/ops";
import { OpsSync } from "./OpsSync";
import { asyncTaskConflictFixture } from "@/api/msw/async-task-fixtures";

function wrapper(children: React.ReactNode) {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } });
  return <QueryClientProvider client={queryClient}>{children}</QueryClientProvider>;
}

function response(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
}

describe("OpsSync · FE-CONSUME-050 audit snapshot", () => {
  afterEach(() => vi.unstubAllGlobals());

  it("coverage peek 空态新形 parse,且旧完整快照 shape 零变", () => {
    const empty = coverageSnapshotResponseSchema.parse(dataSyncCoverageEmptyFixture);
    expect(empty.snapshot).toBeNull();
    expect(empty.refresh_hint).toBe("POST /admin/data-sync/coverage-snapshot/async");
    expect(coverageSnapshotResponseSchema.parse({ snapshot: null }).refresh_hint).toBeUndefined();

    const populated = coverageSnapshotResponseSchema.parse(dataSyncCoverageFixture);
    expect(populated.snapshot?.datasets).toHaveLength(2);
    expect(populated.snapshot?.coverage_issues).toHaveLength(1);
  });

  it("有 snapshot 时渲覆盖摘要、数据日期、生成陈旧度与可用刷新按钮", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async (input: RequestInfo | URL) => {
        const url = String(input instanceof Request ? input.url : input);
        return response(url.includes("/strategy") ? dataSyncStrategyFixture : dataSyncCoverageFixture);
      }),
    );
    render(wrapper(<OpsSync refreshPollMs={20} />));
    expect(await screen.findByText("数据截至 2026-07-15")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "刷新审计" })).toBeEnabled();
    expect(screen.queryByText("暂无审计快照")).not.toBeInTheDocument();
    expect(screen.getAllByText(/覆盖缺口/).length).toBeGreaterThanOrEqual(1);
  });

  it("audit_available=false/audit=null 显诚实空态与真实刷新入口", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async (input: RequestInfo | URL) => {
        const url = String(input instanceof Request ? input.url : input);
        return response(url.includes("/strategy") ? dataSyncStrategyNullAuditFixture : dataSyncCoverageFixture);
      }),
    );
    render(wrapper(<OpsSync refreshPollMs={20} />));
    expect(await screen.findByText("暂无审计快照")).toBeInTheDocument();
    expect(screen.getByText(/不会同步执行耗时精确审计/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "刷新审计" })).toBeEnabled();
  });

  it("coverage 挂起时 strategy 独立正常渲染,审计刷新按钮仍可达", async () => {
    let refreshPosts = 0;
    vi.stubGlobal(
      "fetch",
      vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
        const url = String(input instanceof Request ? input.url : input);
        if (url.includes("/coverage-snapshot/async") && init?.method === "POST") {
          refreshPosts += 1;
          return Promise.resolve(response(coverageRefreshDispatchFixture));
        }
        if (url.includes("/tasks/5050")) return Promise.resolve(response(coverageRefreshTaskDoneFixture));
        if (url.includes("/coverage-snapshot")) {
          return new Promise<Response>((_resolve, reject) => {
            init?.signal?.addEventListener("abort", () => reject(init.signal?.reason ?? new DOMException("Aborted", "AbortError")), { once: true });
          });
        }
        return Promise.resolve(response(dataSyncStrategyNullAuditFixture));
      }),
    );
    const view = render(wrapper(<OpsSync refreshPollMs={20} />));
    expect(await screen.findByText("暂无审计快照")).toBeInTheDocument();
    expect(screen.getByText("同步策略")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "刷新审计" }));
    await waitFor(() => expect(refreshPosts).toBe(1));
    view.unmount();
  });

  it("coverage 超时时仅 coverage 显请求超时与重试,strategy 与审计刷新保持可用", async () => {
    let coverageGets = 0;
    vi.stubGlobal(
      "fetch",
      vi.fn(async (input: RequestInfo | URL) => {
        const url = String(input instanceof Request ? input.url : input);
        if (url.includes("/coverage-snapshot")) {
          coverageGets += 1;
          throw new TimeoutError(20_000);
        }
        return response(dataSyncStrategyNullAuditFixture);
      }),
    );
    render(wrapper(<OpsSync refreshPollMs={20} />));
    expect(await screen.findByText("请求超时")).toBeInTheDocument();
    expect(screen.getByText("同步策略")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "刷新审计" })).toBeEnabled();
    fireEvent.click(screen.getByRole("button", { name: "重试" }));
    await waitFor(() => expect(coverageGets).toBeGreaterThanOrEqual(2));
  });

  it("coverage peek 空态真形显诚实空态,刷新快照走既有异步 POST", async () => {
    let refreshPosts = 0;
    vi.stubGlobal(
      "fetch",
      vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
        const url = String(input instanceof Request ? input.url : input);
        if (url.includes("/coverage-snapshot/async") && init?.method === "POST") {
          refreshPosts += 1;
          return response(coverageRefreshDispatchFixture);
        }
        if (url.includes("/tasks/5050")) return response(coverageRefreshTaskDoneFixture);
        return response(url.includes("/strategy") ? dataSyncStrategyFixture : dataSyncCoverageEmptyFixture);
      }),
    );
    render(wrapper(<OpsSync refreshPollMs={20} />));
    expect(await screen.findByText("暂无覆盖快照")).toBeInTheDocument();
    expect(screen.getByText(/不会同步执行耗时审计/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "刷新快照" }));
    await waitFor(() => expect(refreshPosts).toBe(1));
  });

  it("刷新按钮 POST→task running→轮询 succeeded→失效查询并进入 snapshot 结果态", async () => {
    let taskPolls = 0;
    vi.stubGlobal(
      "fetch",
      vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
        const url = String(input instanceof Request ? input.url : input);
        if (url.includes("/coverage-snapshot/async") && init?.method === "POST") return response(coverageRefreshDispatchFixture);
        if (url.includes("/tasks/5050")) {
          taskPolls += 1;
          return response(taskPolls === 1 ? coverageRefreshTaskRunningFixture : coverageRefreshTaskDoneFixture);
        }
        if (url.includes("/strategy")) return response(taskPolls >= 2 ? dataSyncStrategyFixture : dataSyncStrategyNullAuditFixture);
        return response(dataSyncCoverageFixture);
      }),
    );
    render(wrapper(<OpsSync refreshPollMs={100} />));
    fireEvent.click(await screen.findByRole("button", { name: "刷新审计" }));
    expect(await screen.findByRole("button", { name: "刷新中…" })).toBeDisabled();
    expect(await screen.findByText("数据截至 2026-07-15", {}, { timeout: 3000 })).toBeInTheDocument();
    expect(taskPolls).toBeGreaterThanOrEqual(2);
    expect(screen.getByRole("button", { name: "刷新审计" })).toBeEnabled();
  });

  it("刷新遇 409 显统一提示并接续 existing task，POST 仅一次", async () => {
    let posts = 0;
    let taskPolls = 0;
    vi.stubGlobal(
      "fetch",
      vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
        const url = String(input instanceof Request ? input.url : input);
        if (url.includes("/coverage-snapshot/async") && init?.method === "POST") {
          posts += 1;
          return response(asyncTaskConflictFixture, 409);
        }
        if (url.includes("/tasks/5101")) {
          taskPolls += 1;
          return response(taskPolls === 1 ? coverageRefreshTaskRunningFixture : coverageRefreshTaskDoneFixture);
        }
        if (url.includes("/strategy")) return response(taskPolls >= 2 ? dataSyncStrategyFixture : dataSyncStrategyNullAuditFixture);
        return response(dataSyncCoverageFixture);
      }),
    );
    render(wrapper(<OpsSync refreshPollMs={100} />));
    fireEvent.click(await screen.findByRole("button", { name: "刷新审计" }));
    expect(await screen.findByText("同一资源已有任务运行中")).toBeInTheDocument();
    expect(await screen.findByText("数据截至 2026-07-15", {}, { timeout: 3000 })).toBeInTheDocument();
    expect(screen.getByText("查看进行中任务 #5101")).toBeInTheDocument();
    expect(posts).toBe(1);
    expect(taskPolls).toBeGreaterThanOrEqual(2);
  });
});
