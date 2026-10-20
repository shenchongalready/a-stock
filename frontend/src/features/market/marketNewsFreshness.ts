import type { BadgeTone } from "@/components/ui/Badge";

export const MARKET_NEWS_LIVE_SLA_MS = 15 * 60 * 1000;

type TimeValue = string | number | Date | null | undefined;

function toTimestamp(value: TimeValue): number {
  if (value == null) return Number.NaN;
  if (value instanceof Date) return value.getTime();
  if (typeof value === "number") return value;
  return new Date(value).getTime();
}

export interface MarketNewsFreshnessState {
  live: boolean;
  pulse: boolean;
  tone: Extract<BadgeTone, "live" | "neutral">;
  expiresAt: number | null;
}

/**
 * Market 资讯实时态只由源时间决定；数组序号仅限制前三行可动画。
 * 未来、不可解析、缺失及超过 15 分钟的时间均为中性，禁止伪装 live。
 */
export function marketNewsFreshnessState(
  at: TimeValue,
  index: number,
  now: TimeValue = Date.now(),
): MarketNewsFreshnessState {
  const atMs = toTimestamp(at);
  const nowMs = toTimestamp(now);
  const ageMs = nowMs - atMs;
  const live = Number.isFinite(ageMs) && ageMs >= 0 && ageMs <= MARKET_NEWS_LIVE_SLA_MS;
  return {
    live,
    pulse: live && index < 3,
    tone: live ? "live" : "neutral",
    expiresAt: live ? atMs + MARKET_NEWS_LIVE_SLA_MS + 1 : null,
  };
}
