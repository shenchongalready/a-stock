import { Clock } from "lucide-react";
import { cn } from "@/lib/cn";
import { formatRelativeTime } from "@/lib/format";

/**
 * 新鲜度徽标:显"N 前";超过 staleMs 阈值标"可能滞后"(SPECS ⑤ per 类型阈值)。
 */
export function FreshnessBadge({
  at,
  staleMs,
  className,
}: {
  at: string | number | Date | null | undefined;
  staleMs?: number;
  className?: string;
}) {
  const rel = formatRelativeTime(at);
  let stale = false;
  if (at != null && staleMs) {
    const t = at instanceof Date ? at.getTime() : new Date(at).getTime();
    stale = !Number.isNaN(t) && Date.now() - t > staleMs;
  }
  return (
    <span
      className={cn("inline-flex items-center gap-sp-1 text-xs", stale ? "text-bull-text" : "text-meta", className)}
      title={stale ? "数据可能滞后" : undefined}
    >
      <Clock size={11} aria-hidden />
      {stale ? `可能滞后 · ${rel}` : rel}
    </span>
  );
}
