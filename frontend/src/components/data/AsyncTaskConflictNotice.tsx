import { Badge } from "@/components/ui/Badge";
import type { AsyncTaskConflict } from "@/api/async-task-conflict";
import { cn } from "@/lib/cn";

export function AsyncTaskConflictNotice({
  conflict,
  onDark = false,
  className,
}: {
  conflict?: AsyncTaskConflict | null;
  onDark?: boolean;
  className?: string;
}) {
  if (!conflict) return null;
  return (
    <div
      role="status"
      className={cn(
        "flex flex-wrap items-center gap-sp-2 rounded-btn border border-line px-sp-3 py-sp-2 text-xs",
        onDark ? "bg-dark-hover text-on-dark-2" : "bg-sunken text-secondary",
        className,
      )}
    >
      <Badge tone="warn">任务占用</Badge>
      <span>{conflict.message}</span>
      <span className={cn("num tabular-nums", onDark ? "text-on-dark" : "text-primary")}>{conflict.actionLabel} #{conflict.taskId}</span>
      <span>· 已接续轮询</span>
    </div>
  );
}
