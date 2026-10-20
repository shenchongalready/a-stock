import type { PropsWithChildren } from "react";
import { QueryClient, QueryClientProvider, useQuery } from "@tanstack/react-query";
import { act, renderHook, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { useAckAction, useResolveAction } from "./decision";
import { actionQueueConflictDetailSchema, actionQueueWriteResponseSchema } from "../schemas/decision";

const toasts = vi.hoisted(() => ({ success: vi.fn(), error: vi.fn() }));
vi.mock("sonner", () => ({ toast: toasts }));

type PendingFetch = {
  url: string;
  body: unknown;
  resolve: (response: Response) => void;
};

function json(status: number, body: unknown) {
  return new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
}

function installDelayedFetch() {
  const pending: PendingFetch[] = [];
  const fetchMock = vi.fn((input: RequestInfo | URL, init?: RequestInit) => new Promise<Response>((resolve) => {
    pending.push({
      url: String(input),
      body: init?.body ? JSON.parse(String(init.body)) : null,
      resolve,
    });
  }));
  vi.stubGlobal("fetch", fetchMock);
  return { pending, fetchMock };
}

function setup() {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  });
  const reads = { grouped: 0, flat: 0 };
  const wrapper = ({ children }: PropsWithChildren) => (
    <QueryClientProvider client={client}>{children}</QueryClientProvider>
  );
  function useHarness() {
    useQuery({
      queryKey: ["action-queue", "grouped"],
      queryFn: async () => { reads.grouped += 1; return { groups: [] }; },
      staleTime: Infinity,
    });
    useQuery({
      queryKey: ["action-queue", { status: "pending" }],
      queryFn: async () => { reads.flat += 1; return []; },
      staleTime: Infinity,
    });
    return { ack: useAckAction(), resolve: useResolveAction() };
  }
  return { client, reads, wrapper, useHarness };
}

async function ready(reads: { grouped: number; flat: number }) {
  await waitFor(() => expect(reads).toEqual({ grouped: 1, flat: 1 }));
}

beforeEach(() => {
  toasts.success.mockReset();
  toasts.error.mockReset();
});

afterEach(() => vi.unstubAllGlobals());

describe("Action Queue shared action ownership", () => {
  it.each([
    ["ACK×2", (hooks: ReturnType<ReturnType<typeof setup>["useHarness"]>) => [
      hooks.ack.mutateAsync(11), hooks.ack.mutateAsync(11),
    ], "ACKED"],
    ["resolve×2", (hooks: ReturnType<ReturnType<typeof setup>["useHarness"]>) => [
      hooks.resolve.mutateAsync({ id: 11 }), hooks.resolve.mutateAsync({ id: 11 }),
    ], "DONE"],
    ["ACK→resolve", (hooks: ReturnType<ReturnType<typeof setup>["useHarness"]>) => [
      hooks.ack.mutateAsync(11), hooks.resolve.mutateAsync({ id: 11 }),
    ], "ACKED"],
  ])("同 id %s 只有首意图 POST/toast/刷新", async (_name, trigger, status) => {
    const network = installDelayedFetch();
    const harness = setup();
    const { result } = renderHook(harness.useHarness, { wrapper: harness.wrapper });
    await ready(harness.reads);
    let promises!: Promise<unknown>[];
    act(() => { promises = trigger(result.current); });
    await waitFor(() => expect(network.pending).toHaveLength(1));
    network.pending[0].resolve(json(200, { id: 11, status }));
    await Promise.all(promises);
    await waitFor(() => expect(harness.reads).toEqual({ grouped: 2, flat: 2 }));
    expect(toasts.success).toHaveBeenCalledTimes(1);
    expect(toasts.error).not.toHaveBeenCalled();
  });

  it("不同 id 保持并行", async () => {
    const network = installDelayedFetch();
    const harness = setup();
    const { result } = renderHook(harness.useHarness, { wrapper: harness.wrapper });
    await ready(harness.reads);
    let first!: Promise<unknown>;
    let second!: Promise<unknown>;
    act(() => {
      first = result.current.ack.mutateAsync(11);
      second = result.current.resolve.mutateAsync({ id: 12, status: "DISMISSED" });
    });
    await waitFor(() => expect(network.pending).toHaveLength(2));
    expect(network.pending.map((request) => request.url)).toEqual([
      expect.stringContaining("/action-queue/11/ack"),
      expect.stringContaining("/action-queue/12/resolve"),
    ]);
    network.pending[0].resolve(json(200, { id: 11, status: "ACKED" }));
    network.pending[1].resolve(json(200, { id: 12, status: "DISMISSED" }));
    await Promise.all([first, second]);
    expect(toasts.success).toHaveBeenCalledTimes(2);
  });

  it.each([
    ["异 id", { id: 99, status: "ACKED" }],
    ["异状态", { id: 11, status: "DONE" }],
    ["损坏类型", { id: "11", status: "ACKED" }],
  ])("200 %s 不伪成功并刷新真值", async (_name, payload) => {
    const network = installDelayedFetch();
    const harness = setup();
    const { result } = renderHook(harness.useHarness, { wrapper: harness.wrapper });
    await ready(harness.reads);
    const request = result.current.ack.mutateAsync(11);
    await waitFor(() => expect(network.pending).toHaveLength(1));
    network.pending[0].resolve(json(200, payload));
    await expect(request).rejects.toThrow("待办状态响应异常");
    await waitFor(() => expect(harness.reads).toEqual({ grouped: 2, flat: 2 }));
    expect(toasts.success).not.toHaveBeenCalled();
    expect(toasts.error).toHaveBeenCalledTimes(1);
  });

  it.each([
    [409, { code: "ACTION_QUEUE_STATE_CONFLICT", action_id: 11, current_status: "DONE", requested_status: "ACKED" }],
    [409, null],
    [409, "traceback /tmp/SECRET-RAW"],
    [409, { code: "ACTION_QUEUE_STATE_CONFLICT", action_id: 99, current_status: "DONE", requested_status: "ACKED", secret: "SECRET-RAW" }],
    [404, "owner=/tmp/SECRET-RAW"],
  ])("%s 安全投影、单次刷新且 settle 后可重试", async (status, detail) => {
    const network = installDelayedFetch();
    const harness = setup();
    const { result } = renderHook(harness.useHarness, { wrapper: harness.wrapper });
    await ready(harness.reads);
    const failed = result.current.ack.mutateAsync(11);
    await waitFor(() => expect(network.pending).toHaveLength(1));
    network.pending[0].resolve(json(status, { detail }));
    await expect(failed).rejects.toThrow();
    await waitFor(() => expect(harness.reads).toEqual({ grouped: 2, flat: 2 }));
    const cacheDump = JSON.stringify(harness.client.getMutationCache().getAll().map((item) => item.state.error));
    expect(`${cacheDump}${JSON.stringify(toasts.error.mock.calls)}${document.body.textContent}`).not.toContain("SECRET-RAW");

    const retry = result.current.ack.mutateAsync(11);
    await waitFor(() => expect(network.pending).toHaveLength(2));
    network.pending[1].resolve(json(200, { id: 11, status: "ACKED" }));
    await retry;
    expect(network.fetchMock).toHaveBeenCalledTimes(2);
  });

  it("500 不刷新，释放锁后人工重试只新增一次 POST", async () => {
    const network = installDelayedFetch();
    const harness = setup();
    const { result } = renderHook(harness.useHarness, { wrapper: harness.wrapper });
    await ready(harness.reads);
    const failed = result.current.resolve.mutateAsync({ id: 11 });
    await waitFor(() => expect(network.pending).toHaveLength(1));
    network.pending[0].resolve(json(500, { detail: "SQL SECRET-RAW" }));
    await expect(failed).rejects.toThrow("待办操作失败");
    expect(harness.reads).toEqual({ grouped: 1, flat: 1 });
    const retry = result.current.resolve.mutateAsync({ id: 11 });
    await waitFor(() => expect(network.pending).toHaveLength(2));
    network.pending[1].resolve(json(200, { id: 11, status: "DONE" }));
    await retry;
    expect(network.fetchMock).toHaveBeenCalledTimes(2);
  });

  it("mutate 失败在卸载后不产生未处理 rejection 或重复结算", async () => {
    const network = installDelayedFetch();
    const harness = setup();
    const unhandled = vi.fn();
    window.addEventListener("unhandledrejection", unhandled);
    const { result, unmount } = renderHook(harness.useHarness, { wrapper: harness.wrapper });
    await ready(harness.reads);
    act(() => result.current.ack.mutate(11));
    await waitFor(() => expect(network.pending).toHaveLength(1));
    unmount();
    network.pending[0].resolve(json(500, { detail: "SECRET-RAW" }));
    await waitFor(() => expect(toasts.error).toHaveBeenCalledTimes(1));
    expect(unhandled).not.toHaveBeenCalled();
    window.removeEventListener("unhandledrejection", unhandled);
  });
});

describe("Action Queue strict schemas", () => {
  it("成功响应计数与状态不 coercion", () => {
    expect(actionQueueWriteResponseSchema.parse({ id: 1, status: "ACKED", payload: { secret: "raw" } }))
      .toEqual({ id: 1, status: "ACKED" });
    for (const id of ["1", null, false, 1.2, 0, -1]) {
      expect(actionQueueWriteResponseSchema.safeParse({ id, status: "ACKED" }).success).toBe(false);
    }
  });

  it("409 detail 必须四字段 strict", () => {
    const valid = { code: "ACTION_QUEUE_STATE_CONFLICT", action_id: 1, current_status: "DONE", requested_status: "ACKED" };
    expect(actionQueueConflictDetailSchema.safeParse(valid).success).toBe(true);
    for (const value of [null, "bad", { ...valid, action_id: "1" }, { ...valid, extra: true }, { ...valid, current_status: "UNKNOWN" }]) {
      expect(actionQueueConflictDetailSchema.safeParse(value).success).toBe(false);
    }
  });
});
