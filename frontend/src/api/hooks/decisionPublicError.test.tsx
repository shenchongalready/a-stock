import type { ReactNode } from "react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, renderHook } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { assertNoSensitiveState } from "@/test/sensitiveStateAudit";
import {
  useConfirmTradePlan,
  useCreateAlertRule,
  useCreateTradePlan,
  useLinkTrade,
} from "./decision";

const toast = vi.hoisted(() => ({ success: vi.fn(), error: vi.fn() }));
vi.mock("sonner", () => ({ toast }));

function json(body: unknown, status: number) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

function harness() {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  });
  const wrapper = ({ children }: { children: ReactNode }) => (
    <QueryClientProvider client={client}>{children}</QueryClientProvider>
  );
  return { client, wrapper };
}

function useDecisionWrites() {
  return {
    alert: useCreateAlertRule(),
    confirm: useConfirmTradePlan(),
    create: useCreateTradePlan(),
    link: useLinkTrade(),
  };
}

describe("Decision writes · public error projection", () => {
  afterEach(() => {
    vi.restoreAllMocks();
    vi.clearAllMocks();
    vi.unstubAllGlobals();
  });

  it("400/409/422/500 原始 detail 不进入公开面或 cache", async () => {
    const failures = [
      [400, "RAW-PATH-/srv/alert.py-pseudo-TASK-ERR-ABC"],
      [409, "RAW-SQL-select-confirm-token"],
      [422, "RAW-TOKEN-bearer-plan"],
      [500, "RAW-PROVIDER-trace-link"],
    ] as const;
    const fetchMock = vi.fn();
    for (const [status, marker] of failures) {
      fetchMock.mockResolvedValueOnce(json({ detail: marker }, status));
    }
    vi.stubGlobal("fetch", fetchMock);
    const { client, wrapper } = harness();
    const consoleError = vi.spyOn(console, "error").mockImplementation(() => undefined);
    const consoleWarn = vi.spyOn(console, "warn").mockImplementation(() => undefined);
    const consoleLog = vi.spyOn(console, "log").mockImplementation(() => undefined);
    const { result } = renderHook(useDecisionWrites, { wrapper });

    await act(async () => {
      await expect(result.current.alert.mutateAsync({
        ts_code: "600519.SH",
        rule_type: "PRICE_REACH_BUY",
        comparator: "LTE",
        threshold_value: 1685,
        cooldown_seconds: 3600,
        valid_until: null,
        status: "ACTIVE",
      }, "public-error:alert")).rejects.toThrow("请求失败，请稍后重试");
      await expect(result.current.confirm.mutateAsync({ id: 11, currentStatus: "DRAFT" }))
        .rejects.toThrow("请求冲突，请刷新后重试");
      await expect(result.current.create.mutateAsync({
        ts_code: "600519.SH",
        direction: "BUY",
        source_report_id: 9,
      })).rejects.toThrow("请求参数不完整，请检查后重试");
      await expect(result.current.link.mutateAsync({ id: 11, currentStatus: "ACTIVE", trade_id: 3 }))
        .rejects.toThrow("服务暂时不可用，请稍后重试");
    });

    expect(toast.error.mock.calls).toEqual([
      ["请求失败，请稍后重试"],
      ["请求冲突，请刷新后重试"],
      ["请求参数不完整，请检查后重试"],
      ["服务暂时不可用，请稍后重试"],
    ]);
    for (const [, marker] of failures) {
      expect(() => assertNoSensitiveState({
        sensitive: [{ id: "rawDetail", value: marker }],
        queryClient: client,
        extras: {
          toastCalls: toast.error.mock.calls,
          consoleCalls: [consoleError.mock.calls, consoleWarn.mock.calls, consoleLog.mock.calls],
        },
      })).not.toThrow();
    }
    expect(fetchMock).toHaveBeenCalledTimes(4);
  });

  it("合法 reference 保留，伪 reference 与原文拒绝", async () => {
    const reference = `TASK-ERR-${"B".repeat(32)}`;
    const rawPrefix = "RAW-PROVIDER-/srv/decision.py";
    vi.stubGlobal("fetch", vi.fn(async () => json({ detail: `${rawPrefix} ${reference}` }, 500)));
    const { client, wrapper } = harness();
    const { result } = renderHook(() => useCreateTradePlan(), { wrapper });

    await act(async () => {
      await expect(result.current.mutateAsync({
        ts_code: "600519.SH",
        direction: "BUY",
        source_report_id: 9,
      })).rejects.toThrow(`服务暂时不可用，请稍后重试（参考编号 ${reference}）`);
    });
    expect(toast.error).toHaveBeenCalledWith(`服务暂时不可用，请稍后重试（参考编号 ${reference}）`);
    expect(() => assertNoSensitiveState({
      sensitive: [{ id: "rawDetail", value: rawPrefix }],
      queryClient: client,
      extras: { toastCalls: toast.error.mock.calls },
    })).not.toThrow();
  });
});
