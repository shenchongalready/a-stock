import { z } from "zod";
import { citationSchema } from "./citation";
import { publicDegradeReason } from "@/lib/publicError";

/** 研报(契约 Part B reports)。GET /reports(list)/ premarket/latest / {id}。 */
const strOrNum = z.union([z.string(), z.number()]);

export const INVALID_REPORT_PROVENANCE = Object.freeze({ kind: "invalid_report_provenance" } as const);
export type InvalidReportProvenance = typeof INVALID_REPORT_PROVENANCE;

export type ReportIsoTimestampParts = {
  year: number;
  month: number;
  day: number;
  hour: number;
  minute: number;
  second: number;
  millisecond: number;
  /** null = 后端无 offset，按上海本地墙钟解释。 */
  offsetMinutes: number | null;
};

function daysInMonth(year: number, month: number): number {
  if (month === 2) {
    const leap = year % 4 === 0 && (year % 100 !== 0 || year % 400 === 0);
    return leap ? 29 : 28;
  }
  return [4, 6, 9, 11].includes(month) ? 30 : 31;
}

/** K-19/FE-049：严格 YYYY-MM-DD，禁止 JS Date 自动滚月吞掉坏日期。 */
export function isValidReportCalendarDate(value: unknown): value is string {
  if (typeof value !== "string") return false;
  const match = /^(\d{4})-(\d{2})-(\d{2})$/.exec(value);
  if (!match) return false;
  const year = Number(match[1]);
  const month = Number(match[2]);
  const day = Number(match[3]);
  return year >= 1 && month >= 1 && month <= 12 && day >= 1 && day <= daysInMonth(year, month);
}

/**
 * 合法 ISO 时刻解析。后端存量无 offset 形按上海墙钟解释；有 Z/offset 的形保留瞬时偏移。
 * 只返回结构化字段，不在 schema 层读取宿主时区。
 */
export function parseReportIsoTimestamp(value: unknown): ReportIsoTimestampParts | null {
  if (typeof value !== "string") return null;
  const match = /^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2})(?::(\d{2})(?:\.(\d{1,9}))?)?(Z|[+-]\d{2}:\d{2})?$/i.exec(value);
  if (!match || !isValidReportCalendarDate(`${match[1]}-${match[2]}-${match[3]}`)) return null;

  const hour = Number(match[4]);
  const minute = Number(match[5]);
  const second = Number(match[6] ?? "0");
  if (hour > 23 || minute > 59 || second > 59) return null;

  const zone = match[8];
  let offsetMinutes: number | null = null;
  if (zone?.toUpperCase() === "Z") {
    offsetMinutes = 0;
  } else if (zone) {
    const offsetHour = Number(zone.slice(1, 3));
    const offsetMinute = Number(zone.slice(4, 6));
    // ISO-8601 实用 offset 上限 ±14:00；拒绝 +14:01、+24:00 等自动归一形。
    if (offsetHour > 14 || offsetMinute > 59 || (offsetHour === 14 && offsetMinute !== 0)) return null;
    offsetMinutes = (zone.startsWith("-") ? -1 : 1) * (offsetHour * 60 + offsetMinute);
  }

  return {
    year: Number(match[1]),
    month: Number(match[2]),
    day: Number(match[3]),
    hour,
    minute,
    second,
    millisecond: Number((match[7] ?? "").padEnd(3, "0").slice(0, 3) || "0"),
    offsetMinutes,
  };
}

type ReportProvenanceField = string | null | undefined | InvalidReportProvenance;

const safeCalendarDateFieldSchema = z.unknown().transform((value): ReportProvenanceField => {
  if (value == null) return value;
  return isValidReportCalendarDate(value) ? value : INVALID_REPORT_PROVENANCE;
});

const safeIsoTimestampFieldSchema = z.unknown().transform((value): ReportProvenanceField => {
  if (value == null) return value;
  return parseReportIsoTimestamp(value) ? value as string : INVALID_REPORT_PROVENANCE;
});

const invalidReportDates = {
  report_date: INVALID_REPORT_PROVENANCE,
  market_data_as_of: INVALID_REPORT_PROVENANCE,
  news_cutoff_at: INVALID_REPORT_PROVENANCE,
};

const reportDatesSchema = z.preprocess(
  (value) => value == null || (typeof value === "object" && !Array.isArray(value)) ? value : invalidReportDates,
  z
    .object({
      report_date: safeCalendarDateFieldSchema.optional(),
      market_data_as_of: safeCalendarDateFieldSchema.optional(),
      news_cutoff_at: safeIsoTimestampFieldSchema.optional(),
    })
    .passthrough()
    .nullish(),
);

export const reportRowSchema = z.object({
  id: z.number(),
  legacy_report_id: z.number().nullish(),
  family_id: z.number().nullable().default(null),
  user_id: z.number().nullable(),
  account_id: z.number().nullish(),
  portfolio_id: z.number().nullable().default(null),
  report_type: z.string(),
  title: z.string(),
  file_path: z.string().nullable(),
  status: z.string(),
  generated_at: z.string(),
  created_at: z.string(),
  subject_ts_code: z.string().nullish(),
  // FE-FIDELITY P0-2:列表行置信度(0–1)。当前真后端 list 未返(详情页有)→ nullish 容错,有源即渲、暂不伪造。
  confidence: z.number().nullish(),
});
export type ReportRow = z.infer<typeof reportRowSchema>;

export const reportSectionSchema = z.object({
  key: z.string(),
  title: z.string(),
  content: z.string().nullable(),
  status: z.string(),
  missing_reason: z.string().nullable(),
  citations: z.array(citationSchema).nullish(),
  // FE-FIDELITY P0-2:段级置信度(0–1)。当前真后端段无此字段 → nullish 容错,有源即逐段渲、否则保留报告头整体置信。
  confidence: z.number().nullish(),
});
export type ReportSection = z.infer<typeof reportSectionSchema>;

/** FE-7 P2(K-5):赛道要点(premarket 端点投影**恒有键**·存量报告→空数组;空态两态信号走 sector_digests_meta)。 */
export const sectorDigestPointSchema = z
  .object({ text: z.string(), cites: z.array(z.union([z.number(), z.string()])).default([]) })
  .passthrough();
/** FE-047 覆盖重构:status 五态(每结构赛道恒有一条);后端 B 车中·旧契约无此键 → nullish 防御(缺省按 points 有无回退旧语义)。 */
export const sectorDigestStatusSchema = z.enum([
  "ready",
  "no_actionable_signal",
  "insufficient_news",
  "llm_omitted",
  "invalid_citations",
]);
export type SectorDigestStatus = z.infer<typeof sectorDigestStatusSchema>;
export const sectorDigestSchema = z
  .object({
    sector: z.string(),
    status: sectorDigestStatusSchema.nullish(),
    reason: z.string().nullish(),
    points: z.array(sectorDigestPointSchema).default([]),
  })
  .passthrough();
export type SectorDigest = z.infer<typeof sectorDigestSchema>;

/** FE-047:覆盖率 {covered,total}(structural 恒 12/12 代码保;evidence_backed=ready 数模型保·不设硬目标)。 */
const coverageSchema = z.object({ covered: z.number(), total: z.number() }).passthrough();

export const reportDetailSchema = reportRowSchema.extend({
  // CONTRACT-FINAL K-12:RETRACTED 是合法 200 tombstone，正文恒为 null；
  // 仍由 useReportDetail 走 parseStrict，不能以整包回退掩盖损坏响应。
  content_markdown: z.string().nullable(),
  updated_at: z.string().nullish(),
  retracted_at: z.string().nullish(),
  retracted_reason: z.string().nullish(),
  sections: z.array(reportSectionSchema).nullish(),
  citations: z.array(citationSchema).nullish(),
  confidence: z.number().nullish(),
  model: z.string().nullish(),
  audit_id: strOrNum.nullish(),
  external_audit_id: strOrNum.nullish(),
  missing_sections: z.array(z.string()).nullish(),
  sector_digests: z.array(sectorDigestSchema).default([]),
  // FE-046(O-A H3-1·CONTRACT-FINAL K-5):空数组两态权威信号——degraded:true=故障空/false=真无达标赛道。
  // premarket 恒有此 meta(端点 setdefault·degraded 严格 boolean);跨报告类型对象级 nullish 容错(非 premarket 不背此键)。
  // 旧 sector_digest_meta(单数)为投影漏抽时代死键(后端从未发过该键),随契约废弃删除。
  sector_digests_meta: z
    .object({
      degraded: z.boolean(),
      // reason 可能含 traceback/路径/密钥；进入 cache 前只保留 stage 推导的固定公开类别。
      degrade_reasons: z.array(z.unknown().transform(publicDegradeReason)).default([]),
      // FE-047 双覆盖率 + llm_omitted 哨兵(后端 B 车中 → nullish 防御;存量报告 setdefault 0/12)。
      structural_coverage: coverageSchema.nullish(),
      evidence_backed_coverage: coverageSchema.nullish(),
      llm_omitted: z.number().nullish(),
    })
    .passthrough()
    .nullish(),
  // FE-049 三时间口径(additive·存量报告无此键=诚实缺省):report_date 报告服务日 /
  // market_data_as_of 行情截至=最新已收盘交易日(盘前=上一交易日·可 null)/ news_cutoff_at 新闻截至时刻。
  // 装饰时间逐字段归一：坏值换内部哨兵，不携 raw，也不让单个坏字段放倒 ReportDetail 正文。
  report_dates: reportDatesSchema,
  // FE-049 作用域(latest 端点三级投递:当天用户报告 → 系统公共报告 → 用户旧报兜底):
  // system=调度产公共市场报告 / user=个人账户报告;旧报告无此键。前端徽标义务:两种性质不可无标混显。
  scope: z.enum(["user", "system"]).nullish(),
});
export type ReportDetail = z.infer<typeof reportDetailSchema>;

/** CONTRACT-FINAL K-14:opt-in 列表仅首行可附详情，基础 ReportRow 形态保持不变。 */
export const reportRowWithInitialDetailSchema = reportRowSchema
  .extend({ initial_detail: reportDetailSchema.optional() })
  .strict();
export const reportListWithFirstDetailSchema = z.array(reportRowWithInitialDetailSchema).superRefine((rows, context) => {
  rows.forEach((row, index) => {
    if (index > 0 && row.initial_detail !== undefined) {
      context.addIssue({ code: "custom", path: [index, "initial_detail"], message: "仅首行允许 initial_detail" });
    }
    if (index === 0 && row.initial_detail !== undefined && row.initial_detail.id !== row.id) {
      context.addIssue({ code: "custom", path: [index, "initial_detail", "id"], message: "initial_detail.id 必须等于首行 id" });
    }
  });
});
export type ReportRowWithInitialDetail = z.infer<typeof reportRowWithInitialDetailSchema>;

/** K-12 状态大小写防御：撤回态必须在任何正文/provenance 渲染之前短路。 */
export function isRetractedReport(report: Pick<ReportRow, "status">): boolean {
  return report.status.trim().toUpperCase() === "RETRACTED";
}
