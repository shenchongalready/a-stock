import { cn } from "@/lib/cn";

/** 轻量走势线(SVG polyline)。涨=红(bull)/跌=绿(bear),按首末值定色;不足 2 点显 —。 */
export function Sparkline({ data, width = 64, height = 20, className }: { data: number[]; width?: number; height?: number; className?: string }) {
  if (!data || data.length < 2) return <span className="text-[10px] text-meta">—</span>;
  const min = Math.min(...data);
  const max = Math.max(...data);
  const range = max - min || 1;
  const pts = data
    .map((v, i) => `${(i / (data.length - 1)) * width},${height - ((v - min) / range) * height}`)
    .join(" ");
  const up = data[data.length - 1] >= data[0];
  return (
    <svg width={width} height={height} viewBox={`0 0 ${width} ${height}`} className={cn("overflow-visible", className)} aria-hidden>
      <polyline points={pts} fill="none" strokeWidth={1.5} className={up ? "stroke-bull" : "stroke-bear"} />
    </svg>
  );
}
