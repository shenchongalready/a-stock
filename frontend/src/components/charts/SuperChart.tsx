import type { ReactNode } from "react";
import type { Time } from "lightweight-charts";
import { cn } from "@/lib/cn";
import { Skeleton, ErrorState, EmptyState } from "@/components/ui/DataBlock";
import { useSuperChart } from "./useSuperChart";

export interface LinePoint {
  time: Time;
  value: number;
}
export interface CandlePoint {
  time: Time;
  open: number;
  high: number;
  low: number;
  close: number;
}
export interface VolumePoint {
  time: Time;
  value: number;
  up: boolean;
}

export interface SuperChartProps {
  kind: "line" | "candlestick";
  line?: LinePoint[];
  candles?: CandlePoint[];
  /** 副线(如分时均价)。 */
  avgLine?: LinePoint[];
  /** 昨收基线(虚线)。 */
  baseline?: number;
  volume?: VolumePoint[];
  height?: number;
  title?: ReactNode;
  source?: ReactNode;
  freshness?: ReactNode;
  loading?: boolean;
  error?: boolean;
  onRetry?: () => void;
  /** A3:自定义空态(带行动/数据源态说明);缺省保持「暂无行情数据」。 */
  empty?: ReactNode;
  /**
   * 分时轴(签名复评⑥):time=UTC 墙钟秒 → 完整 HH:MM 标签(修首标签「:30」半截),
   * 且 13:01(A 股午后首分钟点)按盘口惯例标 13:00。仅分时传;日 K/日期轴勿传。
   */
  intradayAxis?: boolean;
  className?: string;
}

/**
 * 统一图表外壳(SPECS ⑧):lightweight-charts + 主题 token + 红涨绿跌 + 空/载/错三态 + 来源/新鲜度。
 * 禁 recharts / 第二套图库;非时序条形(归因)走 visx,不在此。
 */
export function SuperChart({
  kind,
  line,
  candles,
  avgLine,
  baseline,
  volume,
  height = 280,
  title,
  source,
  freshness,
  loading = false,
  error = false,
  onRetry,
  empty,
  intradayAxis = false,
  className,
}: SuperChartProps) {
  const isEmpty = kind === "line" ? !line?.length : !candles?.length;
  const showChart = !loading && !error && !isEmpty;
  const containerRef = useSuperChart({ showChart, kind, line, candles, avgLine, baseline, volume, height, intradayAxis });

  return (
    <div className={cn("flex flex-col overflow-hidden rounded-card border border-line bg-card", className)}>
      {(title || source || freshness) && (
        <div className="flex items-center justify-between gap-sp-3 border-b border-hairline px-sp-4 py-sp-2">
          <div className="text-sm font-medium text-primary">{title}</div>
          <div className="flex items-center gap-sp-3">
            {source}
            {freshness}
          </div>
        </div>
      )}
      <div className="p-sp-2" style={{ minHeight: height }}>
        {loading ? (
          <Skeleton className="h-full w-full" />
        ) : error ? (
          <ErrorState onRetry={onRetry} />
        ) : isEmpty ? (
          empty ?? <EmptyState title="暂无行情数据" />
        ) : (
          <div ref={containerRef} className="h-full w-full" />
        )}
      </div>
    </div>
  );
}
