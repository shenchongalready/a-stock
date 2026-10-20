import { useLayoutEffect, type ReactNode } from "react";
import type { UTCTimestamp } from "lightweight-charts";
import { SuperChart, type LinePoint, type CandlePoint, type VolumePoint } from "./SuperChart";
import { SourceBadge } from "@/components/data/SourceBadge";
import { FreshnessBadge } from "@/components/data/FreshnessBadge";

const BASE = 1717200000; // 固定 epoch 秒(story 不用 Date.now)
const t = (i: number) => (BASE + i * 60) as UTCTimestamp;

const prevClose = 10;
const line: LinePoint[] = Array.from({ length: 60 }, (_, i) => ({
  time: t(i),
  value: prevClose + Math.sin(i / 6) * 0.4 + i * 0.004,
}));
const avg: LinePoint[] = line.map((p, i) => ({ time: p.time, value: prevClose + i * 0.003 }));
const volume: VolumePoint[] = line.map((p, i) => ({ time: p.time, value: 1000 + (i % 7) * 220, up: i % 2 === 0 }));

const candles: CandlePoint[] = Array.from({ length: 40 }, (_, i) => {
  const open = prevClose + Math.sin(i / 5);
  const close = open + (i % 3 === 0 ? 0.3 : -0.25);
  return { time: (BASE + i * 86400) as UTCTimestamp, open, high: Math.max(open, close) + 0.2, low: Math.min(open, close) - 0.2, close };
});

function DarkChartFrame({ children }: { children: ReactNode }) {
  useLayoutEffect(() => {
    const previous = document.documentElement.dataset.theme;
    document.documentElement.dataset.theme = "dark";
    return () => {
      document.documentElement.dataset.theme = previous ?? "light";
    };
  }, []);
  return <div className="w-[44rem] rounded-card bg-page p-sp-3 text-primary">{children}</div>;
}

export const IntradayLine = () => (
  <div className="w-[44rem]">
    <SuperChart
      kind="line"
      line={line}
      avgLine={avg}
      baseline={prevClose}
      volume={volume}
      title="分时"
      source={<SourceBadge label="Tushare" />}
      freshness={<FreshnessBadge at={new Date(BASE * 1000).toISOString()} />}
    />
  </div>
);

export const DailyCandles = () => (
  <div className="w-[44rem]">
    <SuperChart kind="candlestick" candles={candles} baseline={prevClose} title="日 K(红涨绿跌)" source={<SourceBadge label="Tushare" />} />
  </div>
);

export const DarkIntraday = () => (
  <DarkChartFrame>
    <SuperChart kind="line" line={line} avgLine={avg} baseline={prevClose} volume={volume} title="分时 · 暗态" />
  </DarkChartFrame>
);

export const Loading = () => (
  <div className="w-[44rem]">
    <SuperChart kind="line" loading title="分时" />
  </div>
);

export const Empty = () => (
  <div className="w-[44rem]">
    <SuperChart kind="line" line={[]} title="分时" />
  </div>
);

export const Errored = () => (
  <div className="w-[44rem]">
    <SuperChart kind="line" error onRetry={() => {}} title="分时" />
  </div>
);
