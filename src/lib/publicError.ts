import { degradeReason } from "./degradeReason";

const TASK_ERROR_REFERENCE = /^TASK-ERR-[A-F0-9]{32}$/;
const TASK_ERROR_REFERENCE_TOKEN = /(?:^|[^A-Za-z0-9-])(TASK-ERR-[A-F0-9]{32})(?![A-Za-z0-9])/;

const ANNOUNCEMENT_BUSINESS_METRICS = new Set([
  "dividend_ratio",
  "yield_pct",
  "revenue_yoy",
  "profit_yoy",
  "amount",
]);

const ANNOUNCEMENT_PARSE_STATUS: Record<string, string> = {
  parsed: "解析完成",
  metadata_only: "仅元数据",
  no_pdf_url: "无公告附件",
  empty_text: "正文为空",
  download_failed: "附件读取失败",
  parser_unavailable: "解析服务不可用",
  parse_failed: "附件解析失败",
};

const DEGRADE_STAGE: Record<string, { stage: string; label: string }> = {
  sector_digest_llm: { stage: "sector_digest_llm", label: "赛道摘要生成暂不可用" },
  sector_digest: { stage: "sector_digest", label: "赛道摘要暂不可用" },
  news: { stage: "news", label: "新闻数据暂不可用" },
  market: { stage: "market", label: "行情数据暂不可用" },
  node: { stage: "node", label: "上游处理暂不可用" },
};

function isRecord(value: unknown): value is Record<string, unknown> {
  return value !== null && typeof value === "object";
}

export function publicTaskReference(value: unknown): string | null {
  if (typeof value !== "string") return null;
  if (TASK_ERROR_REFERENCE.test(value)) return value;
  return value.match(TASK_ERROR_REFERENCE_TOKEN)?.[1] ?? null;
}

export function isAbortError(error: unknown): boolean {
  return error instanceof DOMException
    ? error.name === "AbortError"
    : isRecord(error) && error.name === "AbortError";
}

export function isTimeoutError(error: unknown): boolean {
  return isRecord(error) && error.name === "TimeoutError";
}

export function publicHttpError(status: number | null | undefined, detail?: unknown): string {
  const summary = status === 404
    ? "请求的资源不存在或已失效"
    : status === 409
      ? "请求冲突，请刷新后重试"
      : status === 413
        ? "文件过大，超过上传限制"
        : status === 422
          ? "请求参数不完整，请检查后重试"
          : status === 503
            ? "服务暂时不可用，请稍后重试"
            : status != null && status >= 500
              ? "服务暂时不可用，请稍后重试"
              : "请求失败，请稍后重试";
  const reference = publicTaskReference(detail);
  return reference ? `${summary}（参考编号 ${reference}）` : summary;
}

/** 标记已经过默认拒绝投影的 HTTP 错误，供调用方保留固定摘要而非原始 detail。 */
export class PublicHttpError extends Error {
  constructor(message: string) {
    super(message);
    this.name = "PublicHttpError";
  }
}

/** ApiError 只留下状态类别与合法 reference；本地 Error 保持原对象。 */
export function toPublicError(error: unknown, fallback: string): Error {
  if (isRecord(error) && typeof error.status === "number") {
    return new PublicHttpError(publicHttpError(error.status, error.detail));
  }
  return error instanceof Error ? error : new Error(fallback);
}

export function publicTaskErrorSummary(status: string | null | undefined, summary: unknown): string | null {
  const normalized = status?.trim().toLowerCase();
  if (!normalized || !["failed", "error", "cancelled", "canceled"].includes(normalized)) return null;
  const label = normalized === "cancelled" || normalized === "canceled" ? "任务已取消" : "任务执行失败，请重试";
  const reference = publicTaskReference(summary);
  return reference ? `${label}（参考编号 ${reference}）` : label;
}

/** provider error 只投影固定分类，永不返回上游原文。 */
export function publicProviderError(value: unknown): string | null {
  if (value == null || (typeof value === "string" && value.trim() === "")) return null;
  if (typeof value !== "string") return "数据源暂时不可用";
  return degradeReason(value);
}

export type PublicDegradeReason = { stage: string; label: string };

/** degrade reason 默认不可信；仅保留已知 stage 的固定中文类别。 */
export function publicDegradeReason(value: unknown): PublicDegradeReason {
  const rawStage = isRecord(value) && typeof value.stage === "string" ? value.stage.trim().toLowerCase() : "";
  return DEGRADE_STAGE[rawStage] ?? { stage: "unknown", label: "上游服务暂不可用" };
}

/**
 * 公告 metrics 正向投影：只让有限数业务指标、已知解析状态和非负页数进入 cache/UI。
 * 路径、错误、parser 内脏及任何未知 scalar 均直接丢弃。
 */
export function projectPublicAnnouncementMetrics(value: unknown): Record<string, number | string> {
  if (!isRecord(value)) return {};
  const projected: Record<string, number | string> = {};
  for (const key of ANNOUNCEMENT_BUSINESS_METRICS) {
    const metric = value[key];
    if (typeof metric === "number" && Number.isFinite(metric)) projected[key] = metric;
  }
  if (typeof value.parse_status === "string") {
    const safeStatus = ANNOUNCEMENT_PARSE_STATUS[value.parse_status.trim().toLowerCase()];
    if (safeStatus) projected.parse_status = safeStatus;
  }
  for (const key of ["page_count", "parsed_pages"] as const) {
    const count = value[key];
    if (typeof count === "number" && Number.isInteger(count) && count >= 0) projected[key] = count;
  }
  return projected;
}
