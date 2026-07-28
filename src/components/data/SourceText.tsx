import { cn } from "@/lib/cn";
import { sourceDisplay } from "@/lib/sourceLabel";

/** A2:来源值渲染件——已知枚举中文 / 未知代码形灰色代码体(title 注原始值)/ 空不渲。 */
export function SourceText({ value, className }: { value?: string | null; className?: string }) {
  const d = sourceDisplay(value);
  if (!d) return null;
  return (
    <span className={cn(d.code && "num text-meta opacity-80", className)} title={d.code ? `原始来源值 ${d.text}(未收录词表)` : undefined}>
      {d.text}
    </span>
  );
}
