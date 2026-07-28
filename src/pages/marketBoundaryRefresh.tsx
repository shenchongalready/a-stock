import { useEffect, useRef } from "react";
import { useQueryClient, type QueryKey } from "@tanstack/react-query";
import { marketClockStore, useMarketClock, type MarketClockStore } from "@/lib/marketClock";

/** 自动边界刷新只覆盖“当前日期/时段”数据；历史、任务、配置及写队列全部 fail-closed。 */
export function isMarketBoundaryRefreshQueryKey(queryKey: QueryKey): boolean {
  const [root, second, third] = queryKey;
  if (root === "report" && second === "premarket" && third === "latest") return true;
  if (root === "analytics" && second === "market" && third === "breadth") return true;
  if (root === "market" && second === "industry-fund-flow") return true;
  if (root === "hot" && (second === "stocks" || second === "concepts")) return true;
  if (root === "news") return true;
  if (root === "quote" && (second === "intraday" || second === "fund-flow")) return true;
  if (root === "account" && second === "overview") return true;
  if (root === "today" && second === "summary") return true;
  return false;
}

/** 单一根协调器；inactive 只 stale，active 由 React Query 以原 key/参数各重取一次。 */
export function MarketBoundaryRefresh({ store = marketClockStore }: { store?: MarketClockStore }) {
  const queryClient = useQueryClient();
  const { refreshRevision } = useMarketClock(store);
  const previousRevision = useRef(refreshRevision);

  useEffect(() => {
    if (refreshRevision === previousRevision.current) return;
    previousRevision.current = refreshRevision;
    void queryClient.invalidateQueries({
      predicate: (query) => isMarketBoundaryRefreshQueryKey(query.queryKey),
      refetchType: "active",
    });
  }, [queryClient, refreshRevision]);

  return null;
}
