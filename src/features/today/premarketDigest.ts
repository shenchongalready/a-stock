import type { Citation } from "@/api/schemas/citation";
import { isValidReportCalendarDate, parseReportIsoTimestamp } from "@/api/schemas/reports";

/**
 * FE-7 P2(K-5):赛道要点 cites(news_id 数组)→ CitationChip 投影(纯函数,可测)。
 * 「新闻 #id」为引用标注(真实 news_id 溯源),非造内容;数字/字符串 id 双容。
 */
export function digestCiteToCitation(cite: number | string): Citation {
  const numeric = typeof cite === "number" ? cite : /^\d+$/.test(cite) ? Number(cite) : null;
  return {
    id: cite,
    news_id: numeric,
    kind: "news",
    title: `新闻 #${cite}`,
  } as Citation;
}

/**
 * FE-047:结构赛道 key → 中文名(镜像后端 data/rss_track_sources.json industries 12 keys)。
 * 未知 key 原样显示(后端名单变更不猜不造,漂移由快照/review 捕获)。
 */
const SECTOR_LABELS: Record<string, string> = {
  ai: "AI / 大模型",
  semi: "半导体 / 芯片",
  robot: "机器人 / 自动化",
  auto: "汽车 / 新能源车",
  energy: "能源 / 新能源",
  bio: "生物医药 / 健康",
  space: "航天 / 太空",
  security: "网络安全",
  tech: "科技 / 互联网",
  consumer: "消费电子 / 数码",
  macro: "财经 / 宏观",
  science: "科学 / 前沿",
};
export function sectorLabel(key: string): string {
  return SECTOR_LABELS[key] ?? key;
}

/**
 * FE-047 五态分渲词表(★严禁「空则隐藏」——非 ready 赛道渲灰态/警报行,不消失):
 * ready→null(正常渲 points);no_actionable_signal/insufficient_news→灰态(诚实弃权/未达门槛);
 * llm_omitted→警报徽标(我方质量漏·非正常空);invalid_citations→引用校验未过(warn 文字)。
 * status 缺省(047 后端未合的旧契约)按 points 有无回退:有观点=ready、空=灰态弃权。
 * 未知新态原样显示(不猜语义)。
 */
export function digestStatusMeta(
  status: string | null | undefined,
  hasPoints: boolean,
): { label: string; tone: "muted" | "warn"; badge?: boolean } | null {
  const s = status ?? (hasPoints ? "ready" : "no_actionable_signal");
  switch (s) {
    case "ready":
      return null;
    case "no_actionable_signal":
      return { label: "暂无可执行信号", tone: "muted" };
    case "insufficient_news":
      return { label: "证据不足(新闻未达门槛)", tone: "muted" };
    case "llm_omitted":
      return { label: "模型漏答 · 质量警报", tone: "warn", badge: true };
    case "invalid_citations":
      return { label: "引用校验未过", tone: "warn" };
    default:
      return { label: s, tone: "muted" };
  }
}

export type ProvenancePresentation =
  | { kind: "missing" }
  | { kind: "invalid" }
  | { kind: "valid"; text: string };

const SHANGHAI_OFFSET_MINUTES = 8 * 60;
const SHANGHAI_DATE_TIME = new Intl.DateTimeFormat("en-CA", {
  timeZone: "Asia/Shanghai",
  year: "numeric",
  month: "2-digit",
  day: "2-digit",
  hour: "2-digit",
  minute: "2-digit",
  hourCycle: "h23",
});

function timestampInstant(value: unknown): Date | null {
  const parts = parseReportIsoTimestamp(value);
  if (!parts) return null;
  const wallClock = new Date(0);
  wallClock.setUTCFullYear(parts.year, parts.month - 1, parts.day);
  wallClock.setUTCHours(parts.hour, parts.minute, parts.second, parts.millisecond);
  const offsetMinutes = parts.offsetMinutes ?? SHANGHAI_OFFSET_MINUTES;
  return new Date(wallClock.getTime() - offsetMinutes * 60_000);
}

function formatShanghaiDateTime(date: Date): string {
  const parts = SHANGHAI_DATE_TIME.formatToParts(date);
  const get = (type: Intl.DateTimeFormatPartTypes) => parts.find((part) => part.type === type)?.value ?? "";
  return `${get("year").padStart(4, "0")}-${get("month")}-${get("day")} ${get("hour")}:${get("minute")}`;
}

export function reportDatePresentation(value: unknown): ProvenancePresentation {
  if (value == null) return { kind: "missing" };
  return isValidReportCalendarDate(value) ? { kind: "valid", text: value } : { kind: "invalid" };
}

export function cutoffTimePresentation(value: unknown): ProvenancePresentation {
  if (value == null) return { kind: "missing" };
  const instant = timestampInstant(value);
  return instant ? { kind: "valid", text: formatShanghaiDateTime(instant) } : { kind: "invalid" };
}

/** FE-016B:合法 ISO 固定投影上海时间；缺失/坏值均不返回 raw。 */
export function fmtCutoffTime(iso: unknown): string | null {
  const presentation = cutoffTimePresentation(iso);
  return presentation.kind === "valid" ? presentation.text : null;
}
