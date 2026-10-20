/**
 * 数字 / 时间格式化单一真相(FRONTEND_ARCHITECTURE §5)。
 * <Num> 与所有读数都调这里,全站不各写各的。
 * 缺失值统一显破折号;不做四舍五入掩盖(精度由调用方按 kind 给)。
 */
import { formatDistanceToNowStrict } from "date-fns";
import { zhCN } from "date-fns/locale";

/** 缺失 / 无意义值的占位符(null / undefined / NaN)。 */
export const DASH = "—";

function isMissing(value: number | null | undefined): value is null | undefined {
  return value === null || value === undefined || Number.isNaN(value);
}

/** 价格 / 一般金额:固定小数位 + 千分位,等宽由 <Num> 的 .num 类负责。 */
export function formatPrice(value: number | null | undefined, digits = 2): string {
  if (isMissing(value)) return DASH;
  return value.toLocaleString("zh-CN", {
    minimumFractionDigits: digits,
    maximumFractionDigits: digits,
  });
}

export type PctMode = "ratio" | "percent";

/**
 * 百分比。pctMode 必给(避免 0.05 / 5 的歧义):
 *  - "ratio":入参是比率(0.0512 → 5.12%)
 *  - "percent":入参已是百分数(5.12 → 5.12%)
 * 正数带 + 号(配合红涨绿跌语义,符号交给 <Num> tone),这里只管数值文本。
 */
export function formatPct(
  value: number | null | undefined,
  opts: { mode: PctMode; digits?: number; signed?: boolean } = { mode: "percent" },
): string {
  if (isMissing(value)) return DASH;
  const { mode, digits = 2, signed = true } = opts;
  const pct = mode === "ratio" ? value * 100 : value;
  const sign = signed && pct > 0 ? "+" : "";
  return `${sign}${pct.toFixed(digits)}%`;
}

/** 大额:按中文习惯压成 万 / 亿,保留小数。负数保号。 */
export function formatLargeNumber(value: number | null | undefined, digits = 2): string {
  if (isMissing(value)) return DASH;
  const abs = Math.abs(value);
  const sign = value < 0 ? "-" : "";
  if (abs >= 1e8) return `${sign}${(abs / 1e8).toFixed(digits)}亿`;
  if (abs >= 1e4) return `${sign}${(abs / 1e4).toFixed(digits)}万`;
  return value.toLocaleString("zh-CN", { maximumFractionDigits: digits });
}

/** 相对时间(新鲜度用):缺失显破折号,否则 "N 前"。 */
export function formatRelativeTime(input: string | number | Date | null | undefined): string {
  if (input === null || input === undefined) return DASH;
  const date = input instanceof Date ? input : new Date(input);
  if (Number.isNaN(date.getTime())) return DASH;
  return formatDistanceToNowStrict(date, { addSuffix: true, locale: zhCN });
}

/** 证券代码规范化展示:去交易所后缀的纯数字代码(600519.SH → 600519)。 */
export function formatCode(tsCode: string | null | undefined): string {
  if (!tsCode) return DASH;
  return tsCode.split(".")[0] ?? tsCode;
}

/** A1:时间戳 → 分钟级(秒/微秒截断,防 `10:15:27.347334` 裸渲)。带日期 → "MM-DD HH:MM";纯时间 → "HH:MM";空 → "—";不可解析原样返回(诚实)。 */
export function formatMinuteTime(value: string | null | undefined): string {
  const s = (value ?? "").trim();
  if (!s) return "—";
  const m = s.match(/^(?:\d{4}-(\d{2})-(\d{2})[T ])?(\d{2}):(\d{2})(?::\d{2}(?:\.\d+)?)?/);
  if (!m) return s;
  const [, mo, d, h, mi] = m;
  return mo ? `${mo}-${d} ${h}:${mi}` : `${h}:${mi}`;
}
