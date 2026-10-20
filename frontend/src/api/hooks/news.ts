import { useQuery } from "@tanstack/react-query";
import { api, unwrapList } from "../client";
import { parseOr } from "../schemas/common";
import { newsRowSchema, holdingsNewsSchema, type HoldingsNews } from "../schemas/news";
import { STALE } from "./staleTimes";

const HOLDINGS_FALLBACK: HoldingsNews = { matched_ts_codes: [], news: [] };

/** GET /news/holdings(持仓相关新闻)。 */
export function useHoldingsNews(params?: Record<string, unknown>) {
  return useQuery({
    queryKey: ["news", "holdings", params ?? null],
    queryFn: ({ signal }) =>
      api.get<unknown>("/news/holdings", params, { signal }).then((d) => parseOr(holdingsNewsSchema, d, HOLDINGS_FALLBACK)),
    staleTime: STALE.analysis,
  });
}

/** GET /news(7x24 / 快报带,Top-N)。 */
export function useNews(params?: Record<string, unknown>) {
  return useQuery({
    queryKey: ["news", params ?? null],
    queryFn: ({ signal }) => api.get<unknown>("/news", params, { signal }).then((d) => unwrapList(d, newsRowSchema)),
    staleTime: STALE.analysis,
  });
}
