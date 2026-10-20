import type { ReactNode } from "react";
import { AlertCircle, Inbox, RefreshCw } from "lucide-react";
import { TimeoutError } from "@/api/client";
import { getParseDiagnostic, type ParseDiagnostic } from "@/api/schemas/common";
import { cn } from "@/lib/cn";

/** 骨架占位(灰脉冲,形状匹配内容,无 layout shift)。 */
export function Skeleton({ className }: { className?: string }) {
  return <div className={cn("animate-pulse rounded-chip bg-skeleton", className)} aria-hidden />;
}

function DefaultSkeleton({ rows = 3, minHeight }: { rows?: number; minHeight?: number }) {
  return (
    <div className="flex flex-col gap-sp-2 py-sp-2" style={minHeight != null ? { minHeight } : undefined} aria-label="加载中" role="status">
      {Array.from({ length: rows }).map((_, i) => (
        <Skeleton key={i} className={cn("h-4", i === 0 ? "w-1/3" : "w-full")} />
      ))}
    </div>
  );
}

export type EmptyKind = "nodata" | "action" | "onboarding";

/** 空态三分(SPECS ①:真无数据 / 待操作 / 空组织引导)。 */
export function EmptyState({
  kind = "nodata",
  title,
  description,
  action,
}: {
  kind?: EmptyKind;
  title?: string;
  description?: ReactNode;
  action?: ReactNode;
}) {
  const defaultTitle = kind === "action" ? "待生成" : kind === "onboarding" ? "尚未开始" : "暂无数据";
  return (
    <div className="flex flex-col items-center justify-center gap-sp-2 py-sp-7 text-center">
      <Inbox size={26} className="text-meta" aria-hidden />
      <p className="text-sm text-secondary">{title ?? defaultTitle}</p>
      {description ? <p className="max-w-xs text-xs text-meta">{description}</p> : null}
      {action ? <div className="mt-sp-1">{action}</div> : null}
    </div>
  );
}

/** 错误态(红弱底 + 重试,不暴露 stack)。 */
export function ErrorState({ onRetry, message }: { onRetry?: () => void; message?: string }) {
  return (
    <div className="flex flex-col items-center gap-sp-3 rounded-card bg-error-surface px-sp-4 py-sp-6 text-center">
      <div className="flex items-center gap-sp-2 text-bull-text">
        <AlertCircle size={18} aria-hidden />
        <span className="text-sm font-medium">{message ?? "读取失败"}</span>
      </div>
      {onRetry ? (
        <button
          type="button"
          onClick={onRetry}
          className="flex items-center gap-sp-1 rounded-btn border border-line px-sp-3 py-sp-1 text-xs text-secondary transition-colors hover:bg-sunken"
        >
          <RefreshCw size={13} aria-hidden /> 重试
        </button>
      ) : null}
    </div>
  );
}

/** partial 横幅(部分可用 / 降级)。 */
export function PartialBanner({ note }: { note?: string }) {
  return (
    <div className="mb-sp-2 rounded-chip bg-error-surface px-sp-3 py-sp-1 text-xs text-secondary">
      {note ?? "部分可用 · 基于部分数据"}
    </div>
  );
}

interface QueryLike<T> {
  data: T | undefined;
  error?: unknown;
  isPending: boolean;
  isError: boolean;
  isFetching?: boolean;
  refetch?: () => void;
}

interface DataBlockProps<T> {
  query: QueryLike<T>;
  children: (data: T) => ReactNode;
  isEmpty?: (data: T) => boolean;
  empty?: ReactNode;
  skeleton?: ReactNode;
  skeletonRows?: number;
  /** F2(批3):loading 骨架预留高度(px),≈稳定态内容高,消数据落地时的 layout shift(CLS);仅默认骨架生效。 */
  skeletonHeight?: number;
  partial?: boolean;
  partialNote?: string;
  errorMessage?: string;
}

function diagnosticNote(diagnostic: ParseDiagnostic | undefined) {
  if (diagnostic?.kind === "fallback") return "响应格式异常，已显示安全空态";
  if (diagnostic?.kind !== "list" || diagnostic.droppedCount === 0) return undefined;
  const dropped = `${diagnostic.droppedCount} 项解析失败，已隐藏`;
  return diagnostic.retainedCount === 0 ? `响应格式异常；${dropped}` : dropped;
}

function mergePartialNote(partial: boolean, partialNote: string | undefined, autoNote: string | undefined) {
  const manualNote = partial ? partialNote ?? "部分可用 · 基于部分数据" : undefined;
  return [manualNote, autoNote].filter((note): note is string => Boolean(note)).join("；") || undefined;
}

/**
 * 五态统一封装(SPECS ①):loading / error / empty / partial / ok。
 * stale(后台刷新失败但有缓存)= 照显数据 + 顶部弱条;不挡交互。401 由 client 全局拦截。
 */
export function DataBlock<T>({
  query,
  children,
  isEmpty,
  empty,
  skeleton,
  skeletonRows = 3,
  skeletonHeight,
  partial = false,
  partialNote,
  errorMessage,
}: DataBlockProps<T>) {
  const { data, error, isPending, isError, refetch } = query;
  const timedOut = error instanceof TimeoutError;

  if (data === undefined) {
    if (isPending) return <>{skeleton ?? <DefaultSkeleton rows={skeletonRows} minHeight={skeletonHeight} />}</>;
    if (isError) return <ErrorState onRetry={refetch} message={timedOut ? "请求超时" : errorMessage} />;
    return empty !== undefined ? <>{empty}</> : <EmptyState />;
  }

  const autoNote = diagnosticNote(getParseDiagnostic(data));
  const bannerNote = mergePartialNote(partial, partialNote, autoNote);
  if (isEmpty?.(data)) {
    return (
      <>
        {autoNote ? <PartialBanner note={bannerNote} /> : null}
        {empty !== undefined ? empty : <EmptyState />}
      </>
    );
  }

  return (
    <>
      {bannerNote ? <PartialBanner note={bannerNote} /> : null}
      {isError ? (
        <div className="mb-sp-2 rounded-chip bg-error-surface px-sp-3 py-sp-1 text-xs text-secondary">
          {timedOut ? "可能滞后 · 请求超时,显示上次数据" : "可能滞后 · 刷新失败,显示上次数据"}
        </div>
      ) : null}
      {children(data)}
    </>
  );
}
