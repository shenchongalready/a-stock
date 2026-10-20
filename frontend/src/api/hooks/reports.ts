import { useQuery, useQueryClient, type QueryKey } from "@tanstack/react-query";
import { api, ApiError, unwrapList } from "../client";
import { parseStrict } from "../schemas/common";
import { reportRowSchema, reportDetailSchema, reportListWithFirstDetailSchema } from "../schemas/reports";
import { STALE } from "./staleTimes";

/** GET /reports(list,zod 逐项容错)。 */
export function useReports(params?: Record<string, unknown>) {
  return useQuery({
    queryKey: ["reports", params ?? null],
    queryFn: ({ signal }) => api.get<unknown>("/reports", params, { signal }).then((d) => unwrapList(d, reportRowSchema)),
    staleTime: STALE.analysis,
  });
}

type FirstDetailOptions = { enabled?: boolean; queryKey?: QueryKey };

/** K-14 opt-in 列表：严格验首行详情，并统一预填详情缓存供既有 useReportDetail 消费。 */
export function useReportsWithFirstDetail(params: Record<string, unknown>, options?: FirstDetailOptions) {
  const queryClient = useQueryClient();
  const requestParams = { ...params, include_first_detail: true };
  return useQuery({
    queryKey: options?.queryKey ?? ["reports", requestParams],
    enabled: options?.enabled ?? true,
    queryFn: async ({ signal }) => {
      const payload = await api.get<unknown>("/reports", requestParams, { signal });
      const rows = parseStrict(reportListWithFirstDetailSchema, payload);
      const detail = rows[0]?.initial_detail;
      if (detail) queryClient.setQueryData(["report", detail.id], detail);
      return rows;
    },
    staleTime: STALE.analysis,
  });
}

/** GET /reports/premarket/latest(单对象,zod 严格)。 */
export function usePremarketLatest() {
  return useQuery({
    queryKey: ["report", "premarket", "latest"],
    queryFn: async ({ signal }) => {
      try {
        const data = await api.get<unknown>("/reports/premarket/latest", undefined, { signal });
        return parseStrict(reportDetailSchema, data);
      } catch (error) {
        if (error instanceof ApiError && error.status === 404) return null;
        throw error;
      }
    },
    staleTime: STALE.analysis,
  });
}

/** GET /reports/{id}(单对象,zod 严格)。 */
export function useReportDetail(id: number | undefined) {
  return useQuery({
    queryKey: ["report", id],
    enabled: id != null,
    queryFn: ({ signal }) => api.get<unknown>(`/reports/${id}`, undefined, { signal }).then((d) => parseStrict(reportDetailSchema, d)),
    staleTime: STALE.analysis,
  });
}
