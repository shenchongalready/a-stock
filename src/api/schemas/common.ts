import { z } from "zod";

export type ParseDiagnostic =
  | Readonly<{ kind: "list"; inputCount: number; retainedCount: number; droppedCount: number }>
  | Readonly<{ kind: "fallback" }>;

const PARSE_DIAGNOSTIC = Symbol("parse-diagnostic");

function isObject(value: unknown): value is object {
  return value !== null && typeof value === "object";
}

function isPlainObject(value: unknown): value is Record<PropertyKey, unknown> {
  if (!isObject(value)) return false;
  const prototype = Object.getPrototypeOf(value);
  return prototype === Object.prototype || prototype === null;
}

function attachDiagnostic<T>(value: T, diagnostic: ParseDiagnostic): T {
  if (!isObject(value)) return value;
  Object.defineProperty(value, PARSE_DIAGNOSTIC, {
    value: Object.freeze(diagnostic),
    enumerable: false,
    configurable: false,
    writable: false,
  });
  return value;
}

function cloneFallback<T>(fallback: T): T {
  if (Array.isArray(fallback)) return fallback.slice() as T;
  if (isPlainObject(fallback)) return { ...fallback } as T;
  return fallback;
}

function attachFallbackDiagnostic<T>(fallback: T): T {
  const result = cloneFallback(fallback);
  return isObject(result) && !Object.is(result, fallback)
    ? attachDiagnostic(result, { kind: "fallback" })
    : result;
}

/** 只读本次解析的安全计数/回退态；私有 Symbol 属性不会进入枚举、JSON 或 storage。 */
export function getParseDiagnostic(value: unknown): ParseDiagnostic | undefined {
  if (!isObject(value)) return undefined;
  const diagnostic = Object.getOwnPropertyDescriptor(value, PARSE_DIAGNOSTIC)?.value as unknown;
  if (!isPlainObject(diagnostic)) return undefined;
  if (diagnostic.kind === "fallback") return { kind: "fallback" };
  if (diagnostic.kind !== "list") return undefined;
  const { inputCount, retainedCount, droppedCount } = diagnostic;
  if (typeof inputCount !== "number" || !Number.isSafeInteger(inputCount)
    || typeof retainedCount !== "number" || !Number.isSafeInteger(retainedCount)
    || typeof droppedCount !== "number" || !Number.isSafeInteger(droppedCount)) return undefined;
  if (inputCount < 0 || retainedCount < 0 || droppedCount < 0 || retainedCount + droppedCount !== inputCount) return undefined;
  return { kind: "list", inputCount, retainedCount, droppedCount };
}

/**
 * zod 边界公共件(FRONTEND_ARCHITECTURE §2:zod 唯一真相 + 容错回退)。
 * - safeParse + 回退:解析失败降级不抛崩(DEV 下告警留痕)。
 * - list 信封:数组直返 或 { rows|items|data }(后端 unwrapList 口径)。
 */

/** 安全解析:成功返回数据,失败回退(不抛)。 */
export function parseOr<T extends z.ZodTypeAny>(schema: T, data: unknown, fallback: z.infer<T>): z.infer<T> {
  const r = schema.safeParse(data);
  if (r.success) return r.data;
  if (import.meta.env.DEV) {
    console.warn("[zod] 响应格式异常，已使用安全回退");
  }
  return attachFallbackDiagnostic(fallback);
}

const listEnvelopeSchema = z.object({
  rows: z.array(z.unknown()).nullish(),
  items: z.array(z.unknown()).nullish(),
  data: z.array(z.unknown()).nullish(),
  total: z.number().nullish(),
  limit: z.number().nullish(),
  offset: z.number().nullish(),
});

interface ExtractedRows {
  rows: unknown[];
  validEnvelope: boolean;
}

function extractRows(payload: unknown): ExtractedRows {
  if (Array.isArray(payload)) return { rows: payload, validEnvelope: true };
  const env = listEnvelopeSchema.safeParse(payload);
  if (!env.success || !isObject(payload)) return { rows: [], validEnvelope: false };
  const hasCollectionKey = ["rows", "items", "data"].some((key) => Object.hasOwn(payload, key));
  if (!hasCollectionKey) return { rows: [], validEnvelope: false };
  return { rows: env.data.rows ?? env.data.items ?? env.data.data ?? [], validEnvelope: true };
}

/**
 * 解 list 信封 + 逐项 zod。坏项跳过(容错:单条脏数据不拖垮整列表)。
 * 用法:`parseListEnvelope(payload, reportRowSchema)`。
 */
export function parseListEnvelope<T extends z.ZodTypeAny>(payload: unknown, itemSchema: T): z.infer<T>[] {
  const out: z.infer<T>[] = [];
  const extracted = extractRows(payload);
  if (!extracted.validEnvelope) {
    if (import.meta.env.DEV) console.warn("[zod] 列表信封格式异常，已使用安全回退");
    return attachDiagnostic(out, { kind: "fallback" });
  }
  const { rows } = extracted;
  let droppedCount = 0;
  for (const item of rows) {
    const r = itemSchema.safeParse(item);
    if (r.success) out.push(r.data);
    else {
      droppedCount += 1;
      if (import.meta.env.DEV) console.warn("[zod] 列表项格式异常，已隐藏");
    }
  }
  return attachDiagnostic(out, {
    kind: "list",
    inputCount: rows.length,
    retainedCount: out.length,
    droppedCount,
  });
}

/**
 * 严格解析(单对象端点用):失败抛错 → React Query isError → DataBlock 错误态(诚实"读取失败",不伪造回退)。
 * 列表端点用 parseListEnvelope(容错跳坏项);单对象用本函数。
 */
export function parseStrict<T extends z.ZodTypeAny>(schema: T, data: unknown): z.infer<T> {
  const r = schema.safeParse(data);
  if (!r.success) {
    if (import.meta.env.DEV) console.warn("[zod] 严格解析失败");
    throw new Error("响应数据格式异常");
  }
  return r.data;
}
