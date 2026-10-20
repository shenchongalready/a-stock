import { cn } from "@/lib/cn";
import { Meter, type MeterTone } from "@/components/ui/Meter";

/**
 * 置信度条(SPECS ⑧):0–1 → 条 + %;无法解析显"未知",**不伪造百分比**。
 * FE-QA-FIX-BATCH2(F4):轨道收编 ui/Meter(「ui/ 有的禁手搓」红线),自带 role=meter + aria-label。
 * 三档色为既有行为原样保留:≥0.66 绿(质量语义"好",非涨跌方向)/ ≥0.33 信息蓝 / 低位红。
 * onDark:深色卡上下文文字走 on-dark 系(浅色系 meta/secondary 在深底不达 AA)。
 */
export function ConfidenceMeter({
  value,
  onDark = false,
  className,
}: {
  value: number | null | undefined;
  onDark?: boolean;
  className?: string;
}) {
  if (value == null || Number.isNaN(value)) {
    return <span className={cn("text-xs", onDark ? "text-on-dark-3" : "text-meta", className)}>置信度 未知</span>;
  }
  const ratio = Math.max(0, Math.min(1, value));
  const pct = Math.round(ratio * 100);
  const tone: MeterTone = ratio >= 0.66 ? "bear" : ratio >= 0.33 ? "info" : "bull";
  return (
    <div className={cn("flex items-center gap-sp-2", className)}>
      <span className={cn("text-xs", onDark ? "text-on-dark-3" : "text-meta")}>置信度</span>
      <Meter value={pct} tone={tone} aria-label="置信度" className="h-1.5 w-16" />
      <span className={cn("num text-xs tabular-nums", onDark ? "text-on-dark-2" : "text-secondary")}>{pct}%</span>
    </div>
  );
}
