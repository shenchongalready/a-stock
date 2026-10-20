import { z } from "zod";

/** 报告就绪度(契约 Part B report readiness)。GET /scan / POST /repair。 */

export const readinessIssueSchema = z.object({
  kind: z.string().nullish(),
  key: z.string().nullish(),
  label: z.string().nullish(),
  status: z.string().nullish(),
  reason: z.string().nullish(),
  items: z.array(z.string()).default([]),
  samples: z.number().nullish(),
});

export const readinessActionSchema = z.object({
  action: z.string().nullish(),
  key: z.string().nullish(),
  label: z.string().nullish(),
  reason: z.string().nullish(),
});

const readinessStockSummarySchema = z
  .object({
    data_quality_grade: z.string().nullish(),
    data_quality_score: z.number().nullish(),
    current_price: z.number().nullish(),
    quote_time: z.string().nullish(),
    composite_score: z.number().nullish(),
    missing_factors: z.array(z.string()).default([]),
    event_samples: z.number().nullish(),
  })
  .nullish();

const readinessCommonShape = {
  ts_code: z.string(),
  generated_at: z.string().nullish(),
  status: z.enum(["ready", "pending"]).nullish(),
  score: z.number().nullish(),
  grade: z.string().nullish(),
  can_generate: z.boolean().default(false),
  summary: readinessStockSummarySchema,
};

/** FE-HANDOFF-055B 新 scan/repair items 摘要形；旧全文字段不进入输出。 */
const readinessSummaryRowSchema = z.object({
  ...readinessCommonShape,
  blocking_count: z.number().int().nonnegative(),
  blocking_keys: z.array(z.string()),
  warning_count: z.number().int().nonnegative(),
  warning_keys: z.array(z.string()),
  recommended_action_keys: z.array(z.string()),
  data_quality_summary: z.record(z.string(), z.unknown()),
});

/** 后端 055B ff 前兼容分支；解析后立刻压成同一摘要形，UI 不再消费全文 reason/items。 */
const legacyReadinessRowSchema = z.object({
  ...readinessCommonShape,
  blocking: z.array(readinessIssueSchema).default([]),
  warnings: z.array(readinessIssueSchema).default([]),
  recommended_actions: z.array(readinessActionSchema).default([]),
  data_quality: z.unknown().nullish(),
});

const legacyQualitySchema = z.object({ summary: z.record(z.string(), z.unknown()).nullish() }).passthrough();
const compactKeys = (values: Array<string | null | undefined>) => values.filter((value): value is string => Boolean(value));

export const readinessRowSchema = z.union([readinessSummaryRowSchema, legacyReadinessRowSchema]).transform((row) => {
  if ("blocking_keys" in row) return row;
  const quality = legacyQualitySchema.safeParse(row.data_quality);
  return {
    ts_code: row.ts_code,
    generated_at: row.generated_at,
    status: row.status,
    score: row.score,
    grade: row.grade,
    can_generate: row.can_generate,
    blocking_count: row.blocking.length,
    blocking_keys: compactKeys(row.blocking.map((item) => item.key ?? item.kind)),
    warning_count: row.warnings.length,
    warning_keys: compactKeys(row.warnings.map((item) => item.key ?? item.kind)),
    recommended_action_keys: compactKeys(row.recommended_actions.map((item) => item.action ?? item.key)),
    summary: row.summary,
    data_quality_summary: quality.success ? quality.data.summary ?? {} : {},
  };
});
export type ReadinessRow = z.infer<typeof readinessRowSchema>;

export const repairRowSchema = z.object({
  ts_code: z.string(),
  actions: z
    .array(
      z.object({
        action: z.string().nullish(),
        ok: z.boolean().default(false),
        error: z.string().nullish(),
        result: z.unknown().nullish(),
      }),
    )
    .default([]),
  improved_score: z.number().nullish(),
});

export const reportReadinessSchema = z.object({
  target_count: z.number().default(0),
  targets: z.array(z.string()).default([]),
  repair: z.boolean().default(false),
  summary: z
    .object({
      count: z.number().default(0),
      ready: z.number().default(0),
      blocked: z.number().default(0),
      with_actions: z.number().default(0),
      grades: z.record(z.string(), z.number()).default({}),
    })
    .default({ count: 0, ready: 0, blocked: 0, with_actions: 0, grades: {} }),
  items: z.array(readinessRowSchema).default([]),
  repaired: z.array(repairRowSchema).default([]),
});
export type ReportReadiness = z.infer<typeof reportReadinessSchema>;
