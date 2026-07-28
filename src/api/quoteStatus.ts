import type { RealtimeQuote } from "./schemas/quotes";
import {
  getMarketSessionState,
  shanghaiClock,
  shanghaiDateKey,
  T_AFTERNOON_OPEN,
  T_AUCTION_OPEN,
  T_MARKET_OPEN,
  T_MORNING_CLOSE,
  type MarketSessionState,
} from "@/lib/session";

export type QuoteStatusKind = "live" | "latest" | "suspended" | "notFound" | "error" | "unknown";

export interface QuoteStatusPresentation {
  kind: QuoteStatusKind;
  label: "实时" | "最新价" | "收盘价" | "停牌" | "暂无行情" | "行情异常" | "状态未知";
  live: boolean;
  pulse: boolean;
  showValues: boolean;
}

/** 行情价必须是有限正数；0/负数/非有限值均不得进入实时或价格展示。 */
export function isValidQuotePrice(price: unknown): price is number {
  return typeof price === "number" && Number.isFinite(price) && price > 0;
}

interface QuoteTimeContext {
  quoteTime?: string | null;
  now?: Date;
  session?: MarketSessionState;
}

const OFFSETLESS_TIME = /^(\d{4})-(\d{2})-(\d{2})[T ](\d{2}):(\d{2}):(\d{2})(?:\.\d{1,6})?$/;
const EXPLICIT_OFFSET_TIME = /^(\d{4})-(\d{2})-(\d{2})[T ](\d{2}):(\d{2}):(\d{2})(?:\.\d{1,6})?(?:Z|[+-]\d{2}:\d{2})$/i;

function shanghaiLocalEpoch(parts: readonly number[]): number | null {
  const [year, month, day, hour, minute, second] = parts;
  const normalized = new Date(Date.UTC(year, month - 1, day, hour, minute, second));
  if (
    normalized.getUTCFullYear() !== year ||
    normalized.getUTCMonth() + 1 !== month ||
    normalized.getUTCDate() !== day ||
    normalized.getUTCHours() !== hour ||
    normalized.getUTCMinutes() !== minute ||
    normalized.getUTCSeconds() !== second
  ) return null;
  return Date.UTC(year, month - 1, day, hour - 8, minute, second);
}

/** 真接口无 offset 时按上海本地解释；带 Z/offset 时先按瞬时投影到上海。 */
export function parseQuoteTime(value: string | null | undefined): Date | null {
  if (!value) return null;
  const offsetless = OFFSETLESS_TIME.exec(value);
  if (offsetless) {
    const epoch = shanghaiLocalEpoch(offsetless.slice(1).map(Number));
    return epoch === null ? null : new Date(epoch);
  }
  const explicit = EXPLICIT_OFFSET_TIME.exec(value);
  if (!explicit || shanghaiLocalEpoch(explicit.slice(1, 7).map(Number)) === null) return null;
  const epoch = Date.parse(value);
  return Number.isFinite(epoch) ? new Date(epoch) : null;
}

function realtimeWindow(session: MarketSessionState, now: Date): { startSecond: number; endSecond: number } | null {
  const nowSecond = shanghaiClock(now).seconds;
  if (session === "pre-open") return { startSecond: T_AUCTION_OPEN * 60, endSecond: nowSecond };
  if (session !== "open") return null;
  if (nowSecond < T_MORNING_CLOSE * 60) return { startSecond: T_MARKET_OPEN * 60, endSecond: nowSecond };
  if (nowSecond >= T_AFTERNOON_OPEN * 60) return { startSecond: T_AFTERNOON_OPEN * 60, endSecond: nowSecond };
  return null;
}

export function isCurrentSessionQuote(quoteTime: string | null | undefined, now: Date, session: MarketSessionState): boolean {
  const parsed = parseQuoteTime(quoteTime);
  const window = realtimeWindow(session, now);
  if (!parsed || !window || parsed.getTime() > now.getTime()) return false;
  if (shanghaiDateKey(parsed) !== shanghaiDateKey(now)) return false;
  const quoteSecond = shanghaiClock(parsed).seconds;
  return quoteSecond >= window.startSecond && quoteSecond <= window.endSecond;
}

/** 后端 status 是唯一状态源，并与有效价共同决定 live/展示；报价对象存在不代表实时。 */
export function quoteStatusPresentation(
  status: string | null | undefined,
  price: number | null | undefined,
  context: QuoteTimeContext = {},
): QuoteStatusPresentation {
  const normalized = status?.trim().toUpperCase();
  const validPrice = isValidQuotePrice(price);
  if (normalized === "OK") {
    if (!validPrice) return { kind: "error", label: "行情异常", live: false, pulse: false, showValues: false };
    const now = context.now ?? new Date();
    const session = context.session ?? getMarketSessionState(now);
    if (isCurrentSessionQuote(context.quoteTime, now, session)) {
      return { kind: "live", label: "实时", live: true, pulse: true, showValues: true };
    }
    const label = session === "after-hours" || session === "weekend" ? "收盘价" : "最新价";
    return { kind: "latest", label, live: false, pulse: false, showValues: true };
  }
  if (normalized === "SUSPENDED") return { kind: "suspended", label: "停牌", live: false, pulse: false, showValues: validPrice };
  if (normalized === "NOT_FOUND") return { kind: "notFound", label: "暂无行情", live: false, pulse: false, showValues: false };
  if (normalized?.startsWith("ERROR")) return { kind: "error", label: "行情异常", live: false, pulse: false, showValues: false };
  return { kind: "unknown", label: "状态未知", live: false, pulse: false, showValues: false };
}

/** 指令条只把 status=OK 且有价格的报价计入 live。 */
export function isLivePricedQuote(
  quote: Pick<RealtimeQuote, "status" | "price" | "quote_time"> | null | undefined,
  context: Omit<QuoteTimeContext, "quoteTime"> = {},
): boolean {
  return quoteStatusPresentation(quote?.status, quote?.price, { ...context, quoteTime: quote?.quote_time }).live;
}
