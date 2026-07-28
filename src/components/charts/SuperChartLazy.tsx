import { lazy, Suspense } from "react";
import type { SuperChartProps } from "./SuperChart";

const Inner = lazy(() => import("./SuperChart").then((m) => ({ default: m.SuperChart })));

/**
 * F-P1-3(FE-PERF-CODESPLIT):图表占位(chunk 加载中)——同 `height` 定高,不致 CLS。
 * 命名导出供 Ladle 快照占位态(lazy resolve 时机不可控,story 直接渲本件)。
 */
export function ChartFallback({ height = 280 }: { height?: number }) {
  return (
    <div style={{ height }} className="flex items-end gap-sp-2 p-sp-3" aria-label="图表加载中" role="status">
      {[0.45, 0.7, 0.55, 0.85, 0.65, 0.95, 0.75].map((h, i) => (
        <div key={i} className="flex-1 animate-pulse rounded-chip bg-skeleton" style={{ height: `${h * 72}%` }} aria-hidden />
      ))}
    </div>
  );
}

/**
 * SuperChart 的 code-split 外壳(签名与 SuperChart 完全一致·只改「怎么加载」):
 * lightweight-charts(~54KB gzip·全站最重依赖之一)出首屏 bundle,首屏先渲其他内容,
 * 图表 chunk 就绪再挂;fallback 用同 height 占位(★配 CLS 占位口径,不撑破布局)。
 */
export function SuperChart(props: SuperChartProps) {
  return (
    <Suspense fallback={<ChartFallback height={props.height} />}>
      <Inner {...props} />
    </Suspense>
  );
}
