/** staleTime 分档(SPECS ⑤:行情秒级、分析分钟级、参考更长)。 */
export const STALE = {
  realtime: 5_000,
  intraday: 30_000,
  daily: 5 * 60_000,
  analysis: 60_000,
  reference: 10 * 60_000,
  ops: 15_000,
} as const;
