import { Database } from "lucide-react";
import { cn } from "@/lib/cn";

/**
 * 来源徽标(铁律):可见文本只显**人话来源名**;原始端点路径仅进 title 调试,**禁渲染端点为可见文本**。
 */
export function SourceBadge({
  label,
  endpoint,
  className,
}: {
  label: string;
  endpoint?: string;
  className?: string;
}) {
  return (
    <span
      className={cn("inline-flex items-center gap-sp-1 text-xs text-meta", className)}
      title={endpoint ? `来源:${label}(${endpoint})` : `来源:${label}`}
    >
      <Database size={11} aria-hidden />
      {label}
    </span>
  );
}
