import { AlertCircle, Clock3, LoaderCircle, RefreshCw } from "lucide-react";
import { Button } from "@/components/ui/Button";
import { cn } from "@/lib/cn";

type EvidenceState = "ready" | "loading" | "error" | "stale" | "empty";

export function secondaryEvidenceState({
  isPending,
  isError,
  hasUsableData,
}: {
  isPending: boolean;
  isError: boolean;
  hasUsableData: boolean;
}): EvidenceState {
  if (isError) return hasUsableData ? "stale" : "error";
  if (isPending) return "loading";
  return hasUsableData ? "ready" : "empty";
}

/** 主证据之外的副查询状态：不遮挡主内容，失败重试也只回调该副查询。 */
export function SecondaryEvidenceState({
  label,
  emptyMessage,
  isPending,
  isError,
  hasUsableData,
  onRetry,
}: {
  label: string;
  emptyMessage: string;
  isPending: boolean;
  isError: boolean;
  hasUsableData: boolean;
  onRetry: () => void;
}) {
  const state = secondaryEvidenceState({ isPending, isError, hasUsableData });
  if (state === "ready") return null;

  const config = {
    loading: { Icon: LoaderCircle, text: `部分可用 · ${label}加载中`, tone: "text-info", spin: true },
    error: { Icon: AlertCircle, text: `部分可用 · ${label}读取失败`, tone: "text-bull-text", spin: false },
    stale: { Icon: Clock3, text: `可能滞后 · ${label}刷新失败，显示上次数据`, tone: "text-warn", spin: false },
    empty: { Icon: AlertCircle, text: emptyMessage, tone: "text-meta", spin: false },
  }[state];
  const { Icon } = config;

  return (
    <div
      className={cn(
        "flex flex-wrap items-center justify-between gap-sp-2 rounded-chip px-sp-3 py-sp-2 text-xs",
        state === "error" ? "bg-error-surface" : state === "stale" ? "bg-warn-surface" : "bg-sunken",
      )}
      role="status"
    >
      <span className={cn("flex items-center gap-sp-2", config.tone)}>
        <Icon size={14} className={cn("shrink-0", config.spin && "animate-spin")} aria-hidden />
        {config.text}
      </span>
      {state === "error" || state === "stale" ? (
        <Button size="sm" variant="secondary" onClick={onRetry} aria-label={`重试${label}`}>
          <RefreshCw size={13} aria-hidden /> 重试
        </Button>
      ) : null}
    </div>
  );
}
