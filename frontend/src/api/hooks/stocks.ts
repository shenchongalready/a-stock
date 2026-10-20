import { useQuery } from "@tanstack/react-query";
import { api, unwrapList } from "../client";
import { parseStrict } from "../schemas/common";
import { financialIndicatorRowSchema, financialTrendsSchema } from "../schemas/financial";
import { STALE } from "./staleTimes";

/** GET /stocks/{code}/financial-indicators(list,允许额外键)。 */
export function useFinancialIndicators(tsCode: string | undefined, params?: Record<string, unknown>) {
  return useQuery({
    queryKey: ["stock", tsCode, "financial-indicators", params ?? null],
    enabled: !!tsCode,
    queryFn: ({ signal }) =>
      api
        .get<unknown>(`/stocks/${tsCode}/financial-indicators`, params, { signal })
        .then((d) => unwrapList(d, financialIndicatorRowSchema)),
    staleTime: STALE.daily,
  });
}

/** GET /analytics/stocks/{code}/financial-trends(ROE/增速趋势;复审:同比 yoy 来源)。 */
export function useFinancialTrends(tsCode: string | undefined) {
  return useQuery({
    queryKey: ["analytics", "financial-trends", tsCode],
    enabled: !!tsCode,
    queryFn: ({ signal }) => api.get<unknown>(`/analytics/stocks/${tsCode}/financial-trends`, undefined, { signal }).then((d) => parseStrict(financialTrendsSchema, d)),
    staleTime: STALE.daily,
  });
}
