import { ChartFallback } from "./SuperChartLazy";
import { MarkdownFallback } from "@/components/data/MarkdownLazy";

/**
 * FE-PERF-CODESPLIT 占位态(chunk 加载中):图表柱形骨架(同 height 定高·不致 CLS)+
 * markdown 文本骨架。就绪态 = 现有 super-chart--* 五张(渲染路径不变)。
 */
export const Fallbacks = () => (
  <div className="flex w-[560px] flex-col gap-sp-4">
    <div className="rounded-card border border-line bg-card">
      <ChartFallback height={280} />
    </div>
    <div className="rounded-card border border-line bg-card px-sp-3">
      <MarkdownFallback />
    </div>
  </div>
);
