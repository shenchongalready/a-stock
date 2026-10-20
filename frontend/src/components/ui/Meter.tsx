import type { CSSProperties } from "react";
import { cn } from "@/lib/cn";

export type MeterTone = "bull" | "bear" | "brand" | "info" | "neutral" | "warn";

const FILL_BG: Record<MeterTone, string> = {
  bull: "bg-bull",
  bear: "bg-bear",
  brand: "bg-brand",
  info: "bg-info",
  neutral: "bg-meta",
  // 状态语义(§2.3 估值色红线):估值分位偏贵档走琥珀,不占涨跌色系。
  warn: "bg-warn",
};

export interface MeterSegment {
  value: number; // 段宽 %(0–100,调用方保证合计 ≤100)
  tone: MeterTone;
}

interface MeterProps {
  /** fill:单向填充(value=0–100);diverging:中线双向发散(value=带号宽度 % · -50–50,正=bull 右/负=bear 左);segments:同轨多段堆叠。 */
  kind?: "fill" | "diverging" | "segments";
  value?: number | null;
  tone?: MeterTone;
  segments?: MeterSegment[];
  /** diverging 基准中线(签名:基准线清晰),默认开。 */
  baseline?: boolean;
  /** 逃生口:动态填充色(如按评级取 token var),优先于 tone。 */
  fillStyle?: CSSProperties;
  /** 轨道覆盖(高度/伸缩等,twMerge 后者胜);默认 h-2。 */
  className?: string;
  "aria-label"?: string;
}

const clamp = (v: number, lo: number, hi: number) => Math.max(lo, Math.min(hi, v));

/**
 * 仪器感线性量表(P0-1,shadcn Progress 派生改 semantic token;收割 ~18 处手搓 `width:%` 条)。
 * 紧凑、零 raw hex;value=null 只渲空轨(诚实,不伪造 0)。数值本身由调用方以 <Num> 同脊呈现。
 */
export function Meter({ kind = "fill", value, tone = "brand", segments, baseline = true, fillStyle, className, "aria-label": ariaLabel }: MeterProps) {
  const track = cn("relative h-2 overflow-hidden rounded-chip bg-sunken", className);
  const meterAria =
    value != null
      ? { role: "meter" as const, "aria-valuenow": Math.round(value), "aria-valuemin": kind === "diverging" ? -50 : 0, "aria-valuemax": kind === "diverging" ? 50 : 100, "aria-label": ariaLabel }
      : { "aria-hidden": true as const };

  if (kind === "segments") {
    return (
      <div className={cn(track, "flex")} aria-label={ariaLabel} role={ariaLabel ? "img" : undefined}>
        {(segments ?? []).map((s, i) => (
          <div key={i} className={cn("h-full", FILL_BG[s.tone])} style={{ width: `${clamp(s.value, 0, 100)}%` }} />
        ))}
      </div>
    );
  }

  if (kind === "diverging") {
    const v = value == null ? null : clamp(value, -50, 50);
    return (
      <div className={track} {...meterAria}>
        {baseline ? <div className="absolute left-1/2 top-0 h-full w-px bg-line" aria-hidden /> : null}
        {v != null && v !== 0 ? (
          v > 0 ? (
            <div className={cn("absolute left-1/2 top-0 h-full rounded-r-chip", FILL_BG[tone === "brand" ? "bull" : tone])} style={{ width: `${v}%`, ...fillStyle }} aria-hidden />
          ) : (
            <div className={cn("absolute right-1/2 top-0 h-full rounded-l-chip", FILL_BG[tone === "brand" ? "bear" : tone])} style={{ width: `${-v}%`, ...fillStyle }} aria-hidden />
          )
        ) : null}
      </div>
    );
  }

  const v = value == null ? null : clamp(value, 0, 100);
  return (
    <div className={track} {...meterAria}>
      {v != null ? <div className={cn("h-full rounded-chip", fillStyle?.background == null ? FILL_BG[tone] : undefined)} style={{ width: `${v}%`, ...fillStyle }} aria-hidden /> : null}
    </div>
  );
}
