import { useEffect, useRef } from "react";
import {
  CandlestickSeries,
  ColorType,
  createChart,
  HistogramSeries,
  LineSeries,
  LineStyle,
  type IChartApi,
  type Time,
} from "lightweight-charts";
import { useUIStore } from "@/state/uiStore";
import type { CandlePoint, LinePoint, VolumePoint } from "./SuperChart";

function tokenColor(name: string): string {
  return getComputedStyle(document.documentElement).getPropertyValue(name).trim();
}

function intradayOptions(enabled: boolean) {
  if (!enabled) return {};
  return {
    fixLeftEdge: true,
    tickMarkFormatter: (t: Time) => {
      if (typeof t !== "number") return "";
      const d = new Date(t * 1000);
      const h = d.getUTCHours();
      const m = h === 13 && d.getUTCMinutes() === 1 ? 0 : d.getUTCMinutes();
      return `${String(h).padStart(2, "0")}:${String(m).padStart(2, "0")}`;
    },
  };
}

function addPriceSeries(chart: IChartApi, input: SuperChartInput, bull: string, bear: string, text: string) {
  if (input.kind === "candlestick" && input.candles?.length) {
    const series = chart.addSeries(CandlestickSeries, {
      upColor: bull, downColor: bear, borderUpColor: bull, borderDownColor: bear, wickUpColor: bull, wickDownColor: bear,
    });
    series.setData(input.candles);
    if (input.baseline != null) series.createPriceLine({ price: input.baseline, color: text, lineStyle: LineStyle.Dashed, lineWidth: 1, title: "昨收" });
  } else if (input.line?.length) {
    const series = chart.addSeries(LineSeries, { color: tokenColor("--text-primary"), lineWidth: 2 });
    series.setData(input.line);
    if (input.baseline != null) series.createPriceLine({ price: input.baseline, color: text, lineStyle: LineStyle.Dashed, lineWidth: 1, title: "昨收" });
  }
}

function addAuxiliarySeries(chart: IChartApi, input: SuperChartInput, bull: string, bear: string) {
  if (input.avgLine?.length) {
    const average = chart.addSeries(LineSeries, { color: tokenColor("--info"), lineWidth: 1 });
    average.setData(input.avgLine);
  }
  if (input.volume?.length) {
    const volume = chart.addSeries(HistogramSeries, { priceFormat: { type: "volume" }, priceScaleId: "vol" });
    chart.priceScale("vol").applyOptions({ scaleMargins: { top: 0.82, bottom: 0 } });
    volume.setData(input.volume.map((point) => ({
      time: point.time, value: point.value, color: point.up ? bull : bear,
    })));
  }
}

interface SuperChartInput {
  showChart: boolean;
  kind: "line" | "candlestick";
  line?: LinePoint[];
  candles?: CandlePoint[];
  avgLine?: LinePoint[];
  baseline?: number;
  volume?: VolumePoint[];
  height: number;
  intradayAxis: boolean;
}

export function useSuperChart(input: SuperChartInput) {
  const containerRef = useRef<HTMLDivElement>(null);
  const resolvedTheme = useUIStore((state) => state.resolvedTheme);
  useEffect(() => {
    if (!input.showChart || !containerRef.current) return;
    const bull = tokenColor("--bull");
    const bear = tokenColor("--bear");
    const text = tokenColor("--text-meta");
    const grid = tokenColor("--chart-grid");
    const axis = tokenColor("--chart-axis");
    const chart = createChart(containerRef.current, {
      height: input.height,
      layout: { background: { type: ColorType.Solid, color: "transparent" }, textColor: text, attributionLogo: false },
      grid: { vertLines: { color: grid }, horzLines: { color: grid } },
      rightPriceScale: { borderColor: axis },
      timeScale: { borderColor: axis, timeVisible: true, ...intradayOptions(input.intradayAxis) },
      crosshair: { mode: 1 },
      autoSize: true,
    });
    addPriceSeries(chart, input, bull, bear, text);
    addAuxiliarySeries(chart, input, bull, bear);
    chart.timeScale().fitContent();
    return () => chart.remove();
  }, [resolvedTheme, input.showChart, input.kind, input.line, input.candles, input.avgLine, input.baseline, input.volume, input.height, input.intradayAxis]);
  return containerRef;
}
