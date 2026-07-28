import { useQueries, useQuery } from "@tanstack/react-query";
import { api, unwrapList } from "../client";
import { parseOr } from "../schemas/common";
import { dailyQuoteRowSchema, technicalSignalsSchema } from "../schemas/symbol";
import { STALE } from "./staleTimes";

/**
 * 批3 A 性能:自选盘 spark/信号仅取表格可见前 N 行(默认 12)+ 缓存,禁全量 N+1。
 * FE-CONSUME-001 b:spark 改**一次批量拉**(`/market/daily-quotes/batch` · FE-HANDOFF-036 #2),消逐股 N 请求。
 */

/**
 * 前 N 行个股近 24 日收盘序列(spark 用)。
 * FE-CONSUME-001 b:`GET /market/daily-quotes/batch?ts_codes=…&limit=`(≤50)一次拉 → 按 `ts_code` 分组、`trade_date` 升序取 close。
 * ⚠️ batch 语义(按 limit 返多日序列 vs 仅最新)以真后端为准;仅返最新则 spark 退化单点、诚实不补。实时报价仍走 QuoteCenter。
 */
export function useWatchlistSparks(codes: string[]) {
  const key = codes.filter(Boolean);
  const q = useQuery({
    queryKey: ["market", "daily-quotes-batch", key],
    enabled: key.length > 0,
    queryFn: ({ signal }) => api.get<unknown>("/market/daily-quotes/batch", { ts_codes: key.join(","), limit: 24 }, { signal }).then((d) => unwrapList(d, dailyQuoteRowSchema)),
    staleTime: STALE.daily,
  });
  const byCode: Record<string, { d: string; c: number }[]> = {};
  for (const r of q.data ?? []) {
    if (!r.ts_code || r.close == null) continue;
    (byCode[r.ts_code] ??= []).push({ d: String(r.trade_date ?? ""), c: r.close });
  }
  const out: Record<string, number[]> = {};
  for (const [code, rows] of Object.entries(byCode)) {
    out[code] = rows.sort((a, b) => a.d.localeCompare(b.d)).map((x) => x.c);
  }
  return out;
}

/** 前 N 行个股技术信号(方向色 + type chip 文案)。 */
export function useWatchlistSignals(codes: string[]) {
  const results = useQueries({
    queries: codes.map((code) => ({
      queryKey: ["technical", "signals", code],
      queryFn: ({ signal }) => api.get<unknown>(`/technical/${code}/signals`, undefined, { signal }).then((d) => parseOr(technicalSignalsSchema, d, { signals: [] })),
      staleTime: STALE.analysis,
      enabled: !!code,
    })),
  });
  const map: Record<string, { direction?: string | null; type?: string | null }> = {};
  codes.forEach((code, i) => {
    const sig = results[i]?.data?.signals?.[0];
    if (sig) map[code] = { direction: sig.direction ?? sig.bias, type: sig.type ?? sig.name };
  });
  return map;
}
