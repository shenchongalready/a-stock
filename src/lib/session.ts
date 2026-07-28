/**
 * 交易时段感知(Asia/Shanghai)。报价中心据此决定盘中轮询 / 盘后静默。
 * 来源:FRONTEND_SPECS ⑤。
 * 时段:集合竞价 9:15–9:30;连续 9:30–11:30 / 13:00–15:00;午休 11:30–13:00。
 * 注意:P0 仅判周末 + 时段,**不含节假日**;节假日日历后续由后端给(缺则保守只判时段)。
 */

export type MarketSessionState =
  | "weekend" // 周末
  | "pre-market" // 开盘前(< 9:15)
  | "pre-open" // 集合竞价 9:15–9:30
  | "open" // 连续交易
  | "lunch" // 午休 11:30–13:00
  | "after-hours"; // 收盘后(>= 15:00)

export const SHANGHAI_TZ = "Asia/Shanghai";

const WEEKDAY_INDEX: Record<string, number> = {
  Sun: 0,
  Mon: 1,
  Tue: 2,
  Wed: 3,
  Thu: 4,
  Fri: 5,
  Sat: 6,
};

export interface ShanghaiClock {
  year: number;
  month: number;
  day: number;
  weekday: number; // 0=周日 … 6=周六
  minutes: number; // 自 00:00 起的分钟数
  seconds: number; // 自 00:00 起的秒数
}

const SHANGHAI_CLOCK_FORMATTER = new Intl.DateTimeFormat("en-CA", {
    timeZone: SHANGHAI_TZ,
    hour12: false,
    hourCycle: "h23",
    weekday: "short",
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
  });

export function shanghaiClock(date: Date): ShanghaiClock {
  const parts = SHANGHAI_CLOCK_FORMATTER.formatToParts(date);

  const get = (type: string) => parts.find((p) => p.type === type)?.value ?? "";
  const hour = Number(get("hour")) % 24;
  const minute = Number(get("minute"));
  const second = Number(get("second"));
  const weekday = WEEKDAY_INDEX[get("weekday")] ?? 0;
  return {
    year: Number(get("year")),
    month: Number(get("month")),
    day: Number(get("day")),
    weekday,
    minutes: hour * 60 + minute,
    seconds: hour * 3600 + minute * 60 + second,
  };
}

export const T_AUCTION_OPEN = 9 * 60 + 15; // 9:15
export const T_MARKET_OPEN = 9 * 60 + 30; // 9:30
export const T_MORNING_CLOSE = 11 * 60 + 30; // 11:30
export const T_AFTERNOON_OPEN = 13 * 60; // 13:00
export const T_MARKET_CLOSE = 15 * 60; // 15:00

export function shanghaiDateKey(date: Date): string {
  const { year, month, day } = shanghaiClock(date);
  return `${year}-${String(month).padStart(2, "0")}-${String(day).padStart(2, "0")}`;
}

export function getMarketSessionState(date: Date = new Date()): MarketSessionState {
  const { weekday, minutes } = shanghaiClock(date);
  if (weekday === 0 || weekday === 6) return "weekend";
  if (minutes < T_AUCTION_OPEN) return "pre-market";
  if (minutes < T_MARKET_OPEN) return "pre-open";
  if (minutes < T_MORNING_CLOSE) return "open";
  if (minutes < T_AFTERNOON_OPEN) return "lunch";
  if (minutes < T_MARKET_CLOSE) return "open";
  return "after-hours";
}

/** 是否应轮询实时行情:连续交易 + 集合竞价(已有报价跳动)。 */
export function isRealtimePolling(state: MarketSessionState = getMarketSessionState()): boolean {
  return state === "open" || state === "pre-open";
}

/** 时段中文标签 + 是否实时跳动(T1-04:原 AppShell SESSION_META / TodayPage SESSION_LABEL 双表收编)。 */
export const SESSION_META: Record<MarketSessionState, { label: string; live: boolean }> = {
  weekend: { label: "休市", live: false },
  "pre-market": { label: "开盘前", live: false },
  "pre-open": { label: "集合竞价", live: true },
  open: { label: "交易中", live: true },
  lunch: { label: "午休", live: false },
  "after-hours": { label: "已收盘", live: false },
};
