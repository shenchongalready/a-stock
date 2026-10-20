import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { QueryClient, QueryObserver, type QueryKey } from "@tanstack/react-query";
import { waitFor } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import {
  invalidateDecisionPlanTruth,
  invalidateThemeMemberTruth,
  invalidateWatchlistLifecycleTruth,
} from "./queryInvalidationPolicies";

function makeClient() {
  const client = new QueryClient();
  const invalidate = vi.spyOn(client, "invalidateQueries").mockResolvedValue(undefined);
  return { client, invalidate };
}

function source(path: string) {
  return readFileSync(resolve(process.cwd(), "src", path), "utf8");
}

async function activeRefetchCounts(
  queryKeys: QueryKey[],
  invalidate: (client: QueryClient) => void | Promise<void>,
  expected: number[],
) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false, staleTime: Infinity } } });
  const requests = queryKeys.map((_, index) => vi.fn(async () => index));
  const observers = queryKeys.map((queryKey, index) => new QueryObserver(client, {
    queryKey,
    queryFn: requests[index],
  }));
  const unsubscribe = observers.map((observer) => observer.subscribe(() => undefined));
  await waitFor(() => requests.forEach((request) => expect(request).toHaveBeenCalledTimes(1)));
  requests.forEach((request) => request.mockClear());
  const completion = invalidate(client);
  await waitFor(() => requests.forEach((request, index) => expect(request).toHaveBeenCalledTimes(expected[index])));
  await waitFor(() => observers.forEach((observer) => expect(observer.getCurrentResult().fetchStatus).toBe("idle")));
  await completion;
  unsubscribe.forEach((release) => release());
  return requests.map((request) => request.mock.calls.length);
}

describe("具名领域失效策略", () => {
  it("Decision 固定按计划、日志顺序各失效一次且返回 void", () => {
    const { client, invalidate } = makeClient();
    expect(invalidateDecisionPlanTruth(client)).toBeUndefined();
    expect(invalidate.mock.calls.map(([filters]) => filters)).toEqual([
      { queryKey: ["trade-plans"] },
      { queryKey: ["decision-journal"] },
    ]);
  });

  it("watchlist 同时启动列表与动作队列失效，并返回等待二者的 Promise", async () => {
    const { client, invalidate } = makeClient();
    const completion = invalidateWatchlistLifecycleTruth(client);
    expect(completion).toBeInstanceOf(Promise);
    expect(invalidate.mock.calls.map(([filters]) => filters)).toEqual([
      { queryKey: ["watchlist"] },
      { queryKey: ["action-queue"] },
    ]);
    await expect(completion).resolves.toBeUndefined();
  });

  it("Theme 原样保留调用方 themeId 并固定成员、主题顺序", () => {
    const { client, invalidate } = makeClient();
    expect(invalidateThemeMemberTruth(client, " 主题-07 ")).toBeUndefined();
    expect(invalidate.mock.calls.map(([filters]) => filters)).toEqual([
      { queryKey: ["themes", " 主题-07 ", "members"] },
      { queryKey: ["themes"] },
    ]);
  });

  it("活跃查询重取数与原组合一致，不改变 Theme 根键的既有重叠匹配", async () => {
    await expect(activeRefetchCounts(
      [["trade-plans", { limit: 50 }], ["decision-journal", { account_id: 7 }]],
      invalidateDecisionPlanTruth,
      [1, 1],
    )).resolves.toEqual([1, 1]);
    await expect(activeRefetchCounts(
      [["watchlist", null], ["action-queue", "grouped"]],
      invalidateWatchlistLifecycleTruth,
      [1, 1],
    )).resolves.toEqual([1, 1]);
    await expect(activeRefetchCounts(
      [["themes", "07", "members"], ["themes", { status: "ACTIVE" }]],
      (client) => invalidateThemeMemberTruth(client, "07"),
      [2, 1],
    )).resolves.toEqual([2, 1]);
  });

  it("inactive 查询只标 stale，不触发后台 GET", async () => {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false, staleTime: Infinity } } });
    const queryKeys = [
      ["trade-plans", { limit: 50 }], ["decision-journal", null],
      ["watchlist", null], ["action-queue", "grouped"],
      ["themes", 7, "members"], ["themes", { status: "ACTIVE" }],
    ] satisfies QueryKey[];
    const requests = queryKeys.map((_, index) => vi.fn(async () => index));
    await Promise.all(queryKeys.map((queryKey, index) => client.fetchQuery({ queryKey, queryFn: requests[index] })));
    requests.forEach((request) => request.mockClear());
    invalidateDecisionPlanTruth(client);
    void invalidateWatchlistLifecycleTruth(client);
    invalidateThemeMemberTruth(client, 7);
    await Promise.resolve();
    expect(requests.map((request) => request.mock.calls.length)).toEqual([0, 0, 0, 0, 0, 0]);
    for (const queryKey of queryKeys) expect(client.getQueryState(queryKey)?.isInvalidated).toBe(true);
  });
});

describe("失效边界静态门", () => {
  it("五个消费文件只调用具名策略，不再手写三组重复组合", () => {
    const decision = source("api/hooks/decisionTradePlans.ts");
    const watchlist = source("api/hooks/watchlist.ts");
    const symbolFollow = source("api/hooks/symbolFollow.ts");
    const discover = source("api/hooks/discover.ts");
    const research = source("api/hooks/research.ts");
    expect(decision.match(/invalidateDecisionPlanTruth\(queryClient\)/g)).toHaveLength(4);
    expect(watchlist.match(/invalidateWatchlistLifecycleTruth\(qc\)/g)).toHaveLength(3);
    expect(symbolFollow.match(/invalidateWatchlistLifecycleTruth\(qc\)/g)).toHaveLength(1);
    expect(research.match(/invalidateWatchlistLifecycleTruth\(qc\)/g)).toHaveLength(1);
    expect(discover.match(/invalidateThemeMemberTruth\(qc, themeId\)/g)).toHaveLength(2);
    expect(watchlist.match(/void invalidateWatchlistLifecycleTruth\(qc\)/g)).toHaveLength(3);
    expect(research.match(/void invalidateWatchlistLifecycleTruth\(qc\)/g)).toHaveLength(1);
    expect(symbolFollow).toContain("await invalidateWatchlistLifecycleTruth(qc)");
    expect(decision).not.toContain("invalidateQueries({ queryKey: [\"trade-plans\"] })");
    expect(decision).not.toContain("invalidateQueries({ queryKey: [\"decision-journal\"] })");
    for (const value of [watchlist, symbolFollow, research]) {
      expect(value).not.toContain("invalidateQueries({ queryKey: [\"watchlist\"] })");
      expect(value).not.toContain("invalidateQueries({ queryKey: [\"action-queue\"] })");
    }
    expect(discover).not.toContain("invalidateQueries({ queryKey: [\"themes\", themeId, \"members\"] })");
  });

  it("具名排除项的特殊选项、predicate 与 auth clear 仍由原 owner 持有", () => {
    expect(source("api/hooks/symbolAnalysis.ts")).toMatch(/refetchType: "(?:active|none)"/);
    expect(source("api/hooks/settings.ts")).toContain("exact: true");
    expect(source("api/hooks/actionQueueActionRunner.ts")).toContain("refetchType: \"active\"");
    expect(source("pages/marketBoundaryRefresh.tsx")).toContain("predicate: (query) => isMarketBoundaryRefreshQueryKey");
    expect(source("api/hooks/portfolio.ts")).toContain("predicate: (query) => isTradeAffectedQuery");
    expect(source("api/hooks/auth.ts")).toContain("qc.clear()");
    expect(source("api/hooks/research.ts")).toContain("predicate: isReportsListQuery");
    expect(source("api/hooks/quant.ts")).toContain("refetchType: \"all\"");
  });
});
