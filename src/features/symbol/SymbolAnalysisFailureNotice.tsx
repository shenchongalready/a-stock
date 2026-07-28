import { AlertTriangle } from "lucide-react";
import { Badge } from "@/components/ui/Badge";

export function SymbolAnalysisFailureNotice({ message }: { message?: string | null }) {
  if (!message) return null;
  return (
    <div role="alert" className="flex flex-wrap items-center gap-sp-2 rounded-btn border border-warn/40 bg-warn-surface px-sp-3 py-sp-2 text-xs text-warn">
      <AlertTriangle size={14} aria-hidden />
      <Badge tone="warn">分析未完成</Badge>
      <span>{message}</span>
      <span>· 可重新发起</span>
    </div>
  );
}
