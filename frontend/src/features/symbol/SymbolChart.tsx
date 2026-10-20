import { useState } from "react";
import type { UTCTimestamp } from "lightweight-charts";
import { SuperChart } from "@/components/charts/SuperChartLazy";
import type { LinePoint, CandlePoint, VolumePoint } from "@/components/charts/SuperChart";
import { SourceBadge } from "@/components/data/SourceBadge";
import { FreshnessBadge } from "@/components/data/FreshnessBadge";
import { EmptyState } from "@/components/ui/DataBlock";
import { Button } from "@/components/ui/Button";
import { useIntraday, useDailyQuotes } from "@/api/hooks/symbol";
import type { IntradayPoint, IntradayResponse } from "@/api/schemas/symbol";
import { DAILY_KLINE_LIMIT, dailyRowsToAscendingCandles, selectDailyRange } from "./symbolChartModel";
import { SymbolChartControls, type SymbolChartMode } from "./SymbolChartControls";

/** source.primary 是源策略，notes 才记录本次实际命中新浪或腾讯回退。 */
export function intradaySourceLabel(source: IntradayResponse["source"]): string {
  if (typeof source === "string") {
    if (source.toLowerCase().includes("tencent")) return "腾讯分时 · 回退";
    if (source.toLowerCase().includes("sina")) return "新浪分时";
    return `分时 · ${source}`;
  }
  const notes = Array.isArray(source?.notes) ? source.notes : source?.notes ? [source.notes] : [];
  if (notes.some((note) => note.includes("today_points_from_tencent_minute"))) return "腾讯分时 · 回退";
  if (notes.some((note) => note.includes("today_points_from_sina_minline"))) return "新浪分时";
  if (notes.some((note) => note.includes("today_points_from_sina_kline"))) return "新浪 1 分钟线";
  if (source?.primary) return `分时 · ${source.primary}`;
  return "分时来源未知";
}

/** 简单移动平均(MA);candles 升序,返与 candle 对齐的 LinePoint。 */
function sma(candles: CandlePoint[], period: number): LinePoint[] {
  if (candles.length < period) return [];
  const out: LinePoint[] = [];
  let sum = 0;
  for (let i = 0; i < candles.length; i++) {
    sum += candles[i].close;
    if (i >= period) sum -= candles[i - period].close;
    if (i >= period - 1) out.push({ time: candles[i].time, value: Math.round((sum / period) * 100) / 100 });
  }
  return out;
}


/** 分时 HH:MM:SS + trade_date → UTC 秒(存墙钟,轴显 09:30,不做时区偏移)。 */
function intradayTime(date: string | undefined, hms: string): UTCTimestamp {
  const d = (date ?? "").replace(/-/g, "");
  const [h, mi, s] = hms.split(":").map((x) => Number(x) || 0);
  if (d.length === 8) {
    return Math.floor(Date.UTC(+d.slice(0, 4), +d.slice(4, 6) - 1, +d.slice(6, 8), h, mi, s) / 1000) as UTCTimestamp;
  }
  return Math.floor(Date.UTC(1970, 0, 1, h, mi, s) / 1000) as UTCTimestamp;
}

/** Z2 SuperChart(PAGESPEC §2 `.dc 2245`):分时(today_points,价格+均价+昨收基线+量)/ 日 K 切换。 */
export function SymbolChart({ code }: { code: string }) {
  const [mode, setMode] = useState<SymbolChartMode>("intraday");
  const [rangeN, setRangeN] = useState(120);
  const [showMa, setShowMa] = useState(true);
  const intraday = useIntraday(mode === "intraday" ? code : undefined);
  const daily = useDailyQuotes(mode === "daily" ? code : undefined, { limit: DAILY_KLINE_LIMIT });

  const date = intraday.data?.trade_date ?? undefined;
  const pts: IntradayPoint[] = intraday.data?.today_points ?? [];
  const line: LinePoint[] = pts.filter((p) => p.price != null).map((p) => ({ time: intradayTime(date, p.time), value: p.price as number }));
  const avgLine: LinePoint[] = pts.filter((p) => p.avg_price != null).map((p) => ({ time: intradayTime(date, p.time), value: p.avg_price as number }));
  const prevClose = intraday.data?.prev_close ?? undefined;
  const volume: VolumePoint[] = pts
    .filter((p) => p.volume != null)
    .map((p) => ({ time: intradayTime(date, p.time), value: p.volume as number, up: (p.price ?? 0) >= (prevClose ?? 0) }));
  const allCandles = dailyRowsToAscendingCandles(daily.data ?? []);
  // A4:日K 按区间裁窗 + MA20 叠加(复用 avgLine 通道,--info 色)。
  const candles = mode === "daily" ? selectDailyRange(allCandles, rangeN) : allCandles;
  const maLine = mode === "daily" && showMa ? sma(candles, 20) : [];
  const latestDailyTradeDate = candles.length > 0 ? String(candles[candles.length - 1].time) : undefined;

  const active = mode === "intraday" ? intraday : daily;
  const sourceLabel = mode === "intraday" ? intradaySourceLabel(intraday.data?.source) : "Tushare 日线";
  const sourceEndpoint = mode === "intraday" ? "/quote/intraday/{code}" : "/stocks/{code}/daily-quotes";
  const freshnessAt = mode === "intraday" ? intraday.data?.fetched_at : latestDailyTradeDate;

  return (
    <div className="flex flex-col gap-sp-2">
      {/* A4 工具栏;crosshair 用 SuperChart 内置,不另造 readout。 */}
      <SymbolChartControls
        mode={mode}
        rangeN={rangeN}
        showMa={showMa}
        onModeChange={setMode}
        onRangeChange={setRangeN}
        onToggleMa={() => setShowMa((value) => !value)}
      />
      <SuperChart
        kind={mode === "intraday" ? "line" : "candlestick"}
        line={mode === "intraday" ? line : undefined}
        avgLine={mode === "intraday" ? avgLine : maLine.length ? maLine : undefined}
        volume={mode === "intraday" ? volume : undefined}
        candles={mode === "daily" ? candles : undefined}
        baseline={mode === "intraday" ? prevClose : undefined}
        intradayAxis={mode === "intraday"}
        height={320}
        loading={active.isPending}
        error={active.isError}
        onRetry={active.refetch}
        empty={
          mode === "intraday" ? (
            // A3:分时空态给行动——切日 K + 数据源态说明(上游本时段未返点位,非前端故障)。
            <EmptyState
              kind="action"
              title="暂无分时数据"
              description="分时上游(sina minline / tencent minute)本时段未返回点位——盘前或源降级时常见,日 K 不受影响。"
              action={
                <Button variant="secondary" size="sm" onClick={() => setMode("daily")}>
                  切至日 K
                </Button>
              }
            />
          ) : undefined
        }
        source={<SourceBadge label={sourceLabel} endpoint={sourceEndpoint} />}
        freshness={<FreshnessBadge at={freshnessAt} />}
      />
    </div>
  );
}
