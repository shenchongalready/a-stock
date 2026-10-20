function isRecord(value: unknown): value is Record<string, unknown> {
  return value !== null && typeof value === "object" && !Array.isArray(value);
}

function hasOnly(value: unknown, expected: Record<string, unknown>): boolean {
  if (!isRecord(value)) return false;
  const keys = Object.keys(value);
  return keys.length === Object.keys(expected).length && keys.every((key) => value[key] === expected[key]);
}

/** 今日页手动刷新白名单；动态 code 族只刷新当前活跃实例，避免扫到别页缓存。 */
export function isTodayRefreshQueryKey(queryKey: readonly unknown[], isActive: boolean): boolean {
  const [root, second, third] = queryKey;

  if (root === "quote" && second === "realtime") return isActive;
  if (root === "market" && second === "daily-quotes-batch") return isActive;
  if (root === "technical" && second === "signals") return isActive;

  if (queryKey.length === 3 && root === "account" && second === "overview" && third === null) return true;
  if (queryKey.length === 2 && root === "action-queue" && second === "grouped") return true;
  if (queryKey.length === 2 && root === "action-queue" && hasOnly(second, { status: "pending" })) return true;
  if (queryKey.length === 2 && root === "watchlist" && second === null) return true;
  if (queryKey.length === 3 && root === "investment-accounts" && second === "positions" && third === null) return true;
  if (queryKey.length === 3 && root === "market" && second === "industry-fund-flow" && third === null) return true;
  if (queryKey.length === 3 && root === "report" && second === "premarket" && third === "latest") return true;
  if (queryKey.length === 2 && root === "trade-plans" && hasOnly(second, { status: "DRAFT" })) return true;
  if (queryKey.length === 2 && root === "trade-plans" && hasOnly(second, { status: "ACTIVE" })) return true;
  if (queryKey.length === 3 && root === "analytics" && second === "market" && third === "breadth") return true;
  if (queryKey.length === 3 && root === "news" && second === "holdings" && third === null) return true;
  if (queryKey.length === 2 && root === "news" && hasOnly(second, { match_method: "targeted_fetch", limit: 3 })) return true;
  if (queryKey.length === 2 && root === "news" && hasOnly(second, { limit: 12 })) return true;
  if (queryKey.length === 2 && root === "reports" && hasOnly(second, { limit: 5 })) return true;

  return false;
}
