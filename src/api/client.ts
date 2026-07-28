import type { z } from "zod";
import { API_BASE } from "@/lib/constants";
import { parseListEnvelope } from "./schemas/common";
import {
  areAuthWritesFrozen,
  AuthWriteFrozenError,
  classifyAuthRequest,
  getAuthGeneration,
  shouldDispatchUnauthorized,
  type UnauthorizedEventDetail,
} from "./authCoordinator";

/**
 * 薄 typed api client(数据层单一真相,FRONTEND_ARCHITECTURE §2)。
 * - 拼 URL + 传输 + 错误归一(后端 {"detail":...} 契约)。
 * - CSRF:非安全方法带 X-CSRF-Token(从 cookie / 上次响应头)。
 * - success 信封:后端 {success,message,data} 自动解包 data。
 * - 401 拦截:派发 `api:unauthorized` 事件 → AuthProvider 清会话跳登录(SPECS ④)。
 * - **不在此做 zod**:解析在 api/schemas;client 只传输 + list 信封解包。
 */

const CSRF_COOKIE = "a_stock_csrf";
const CSRF_HEADER = "X-CSRF-Token";
const UNSAFE_METHODS = new Set(["POST", "PUT", "PATCH", "DELETE"]);
let latestCsrfToken: string | null = null;

export const DEFAULT_TIMEOUT_MS = 20_000;
export const LONG_TIMEOUT_MS = 60_000;

export interface RequestOptions {
  signal?: AbortSignal;
  timeoutMs?: number;
  /** 认证协调器做有界 /auth/me 对账时自行收口 401，避免重复广播。 */
  suppressUnauthorized?: boolean;
}

export const UNAUTHORIZED_EVENT = "api:unauthorized";

export class ApiError extends Error {
  readonly status: number;
  readonly detail: unknown;
  constructor(message: string, status: number, detail: unknown) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.detail = detail;
  }
}

export class TimeoutError extends Error {
  readonly timeoutMs: number;
  constructor(timeoutMs: number) {
    super("请求超时");
    this.name = "TimeoutError";
    this.timeoutMs = timeoutMs;
  }
}

export type QueryParams = Record<string, unknown>;

function isRecord(value: unknown): value is Record<string, unknown> {
  return value !== null && typeof value === "object";
}

function isMultipartBody(body: unknown): body is FormData {
  return typeof FormData !== "undefined" && body instanceof FormData;
}

function transportBody(body: unknown) {
  return body === undefined ? undefined : isMultipartBody(body) ? body : JSON.stringify(body);
}

function readCookie(name: string): string | null {
  if (typeof document === "undefined") return null;
  const prefix = `${encodeURIComponent(name)}=`;
  const hit = document.cookie
    .split(";")
    .map((part) => part.trim())
    .find((part) => part.startsWith(prefix));
  return hit ? decodeURIComponent(hit.slice(prefix.length)) : null;
}

function buildUrl(path: string, params?: QueryParams): string {
  const origin = typeof window !== "undefined" ? window.location.origin : "http://localhost";
  const url = new URL(`${API_BASE}${path.startsWith("/") ? path : `/${path}`}`, origin);
  if (params) {
    for (const [key, value] of Object.entries(params)) {
      if (value === undefined || value === null || value === "") continue;
      if (Array.isArray(value)) value.forEach((v) => url.searchParams.append(key, String(v)));
      else url.searchParams.set(key, String(value));
    }
  }
  return url.toString();
}

async function request<T>(
  method: string,
  path: string,
  body?: unknown,
  params?: QueryParams,
  opts?: RequestOptions,
): Promise<T> {
  const requestGeneration = getAuthGeneration();
  const requestCategory = classifyAuthRequest(path);
  if (UNSAFE_METHODS.has(method.toUpperCase()) && requestCategory === "protected" && areAuthWritesFrozen()) {
    throw new AuthWriteFrozenError();
  }
  const headers: Record<string, string> = { Accept: "application/json" };
  if (body !== undefined && !isMultipartBody(body)) headers["Content-Type"] = "application/json";
  if (UNSAFE_METHODS.has(method.toUpperCase())) {
    const csrf = readCookie(CSRF_COOKIE) ?? latestCsrfToken;
    if (csrf) headers[CSRF_HEADER] = csrf;
  }

  const controller = new AbortController();
  const timeoutMs = opts?.timeoutMs ?? DEFAULT_TIMEOUT_MS;
  const externalSignal = opts?.signal;
  let timedOut = false;
  let externallyAborted = false;
  const abortFromExternal = () => {
    externallyAborted = true;
    controller.abort(externalSignal?.reason);
  };
  if (externalSignal?.aborted) abortFromExternal();
  else externalSignal?.addEventListener("abort", abortFromExternal, { once: true });
  const timeoutId = setTimeout(() => {
    if (externallyAborted) return;
    timedOut = true;
    controller.abort();
  }, timeoutMs);

  try {
    const resp = await fetch(buildUrl(path, params), {
      method,
      headers,
      credentials: "include", // token 走 httpOnly cookie,不放 localStorage
      body: transportBody(body),
      signal: controller.signal,
    });
    latestCsrfToken = resp.headers.get(CSRF_HEADER) ?? latestCsrfToken;

    if (
      resp.status === 401
      && !opts?.suppressUnauthorized
      && shouldDispatchUnauthorized(requestCategory)
      && typeof window !== "undefined"
    ) {
      const detail: UnauthorizedEventDetail = { generation: requestGeneration, category: requestCategory };
      window.dispatchEvent(new CustomEvent(UNAUTHORIZED_EVENT, { detail }));
    }

    const text = await resp.text();
    let payload: unknown;
    try {
      payload = text ? JSON.parse(text) : undefined;
    } catch {
      payload = text;
    }

    if (!resp.ok) {
      const detail = isRecord(payload) && "detail" in payload ? payload.detail : payload;
      throw new ApiError(`HTTP ${resp.status}`, resp.status, detail);
    }
    if (resp.status === 204) return undefined as T;
    // 后端统一 {success,message,data} → 解包 data
    if (isRecord(payload) && "data" in payload && "success" in payload) return payload.data as T;
    return payload as T;
  } catch (error) {
    if (timedOut) throw new TimeoutError(timeoutMs);
    throw error;
  } finally {
    clearTimeout(timeoutId);
    externalSignal?.removeEventListener("abort", abortFromExternal);
  }
}

export const api = {
  get: <T>(path: string, params?: QueryParams, opts?: RequestOptions) => request<T>("GET", path, undefined, params, opts),
  post: <T>(path: string, body?: unknown, params?: QueryParams, opts?: RequestOptions) => request<T>("POST", path, body, params, opts),
  put: <T>(path: string, body?: unknown, params?: QueryParams, opts?: RequestOptions) => request<T>("PUT", path, body, params, opts),
  patch: <T>(path: string, body?: unknown, params?: QueryParams, opts?: RequestOptions) => request<T>("PATCH", path, body, params, opts),
  del: <T>(path: string, params?: QueryParams, opts?: RequestOptions) => request<T>("DELETE", path, undefined, params, opts),
};

type ListEnvelope<T> = { rows?: T[] | null; items?: T[] | null; data?: T[] | null };

/** list 信封解包。带 schema 时逐项过 zod(容错跳坏项);不带时裸取数组。 */
export function unwrapList<T>(response: T[] | ListEnvelope<T> | null | undefined): T[];
export function unwrapList<TSchema extends z.ZodTypeAny>(response: unknown, schema: TSchema): z.infer<TSchema>[];
export function unwrapList<T, TSchema extends z.ZodTypeAny>(
  response: T[] | ListEnvelope<T> | unknown,
  schema?: TSchema,
): T[] | z.infer<TSchema>[] {
  if (schema) return parseListEnvelope(response, schema);
  if (Array.isArray(response)) return response;
  if (isRecord(response)) {
    const env = response as ListEnvelope<T>;
    return (env.rows ?? env.items ?? env.data ?? []) as T[];
  }
  return [];
}
