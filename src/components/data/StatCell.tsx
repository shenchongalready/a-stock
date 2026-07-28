import type { ReactNode } from "react";
import { cn } from "@/lib/cn";

/**
 * KPI 读数(label + 主角大数 + 可选 sub)。每块一个主角数字,其余下沉(TECHNICAL §2.5)。
 * value 传 <Num>;sub 可挂涨跌 <Num tone="auto">。
 * F3 字号线:value 主数 text-2xl(24px,WCAG large 线上)→ 带涨跌 tone 的 value 配 `sig` 留鲜签名色;
 * sub 是小字 → 走 <Num> 默认 -text(勿加 sig)。
 */
export function StatCell({
  label,
  value,
  sub,
  onDark = false,
  className,
}: {
  label: ReactNode;
  value: ReactNode;
  sub?: ReactNode;
  onDark?: boolean;
  className?: string;
}) {
  return (
    <div className={cn("flex flex-col gap-sp-1", className)}>
      <span className={cn("text-xs", onDark ? "text-on-dark-3" : "text-meta")}>{label}</span>
      <span className="text-2xl font-semibold leading-none">{value}</span>
      {sub ? <span className={cn("text-xs", onDark ? "text-on-dark-2" : "text-secondary")}>{sub}</span> : null}
    </div>
  );
}
