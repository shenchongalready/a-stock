import { RefreshCw } from "lucide-react";
import { useNavigate } from "react-router-dom";
import { useQueryClient } from "@tanstack/react-query";
import { Dot } from "@/components/ui/Badge";
import { Button } from "@/components/ui/Button";
import { SESSION_META } from "@/lib/session";
import { useMarketClock } from "@/lib/marketClock";
import { CommandStrip } from "@/features/today/CommandStrip";
import { TodayTodo } from "@/features/today/TodayTodo";
import { WatchTable } from "@/features/today/WatchTable";
import { SectorHeatmap } from "@/features/today/SectorHeatmap";
import { PremarketBrief } from "@/features/today/PremarketBrief";
import { PriorityDecisions } from "@/features/today/PriorityDecisions";
import { TodayPriority } from "@/features/today/TodayPriority";
import { MarketBreadth } from "@/features/today/MarketBreadth";
import { HoldingsNews } from "@/features/today/HoldingsNews";
import { RecentReports } from "@/features/today/RecentReports";
import { MarketTape } from "@/features/today/MarketTape";
import { LazyMount } from "@/components/data/LazyMount";
import { isTodayRefreshQueryKey } from "./todayRefresh";
import type { MarketSessionState } from "@/lib/session";

export function TodaySessionStatus({ session }: { session: MarketSessionState }) {
  const meta = SESSION_META[session];
  return (
    <div className="flex items-center gap-sp-2">
      <Dot tone={meta.live ? "live" : "neutral"} pulse={meta.live} />
      <span className="text-xs text-meta">今日 · {meta.label}</span>
    </div>
  );
}

/** 今日 `/`(PAGESPEC §1 `.dc 99–418`):摘要 + 跳转为主;每块挂来源/新鲜度。页面只组合 features/today。 */
export default function TodayPage() {
  const navigate = useNavigate();
  const qc = useQueryClient();
  const { session } = useMarketClock();

  return (
    <div className="flex flex-col gap-sp-3">
      <div className="flex items-end justify-between gap-sp-4">
        <TodaySessionStatus session={session} />
        <div className="flex items-center gap-sp-2">
          <Button
            variant="secondary"
            size="sm"
            onClick={() => void qc.invalidateQueries({ predicate: (query) => isTodayRefreshQueryKey(query.queryKey, query.isActive()) })}
          >
            <RefreshCw size={14} aria-hidden /> 刷新
          </Button>
          <Button variant="primary" size="sm" onClick={() => navigate("/lab")}>
            生成今日简报
          </Button>
        </div>
      </div>

      <CommandStrip />

      <div className="grid grid-cols-1 gap-sp-3 lg:grid-cols-[1.66fr_1fr]">
        <div className="flex min-w-0 flex-col gap-sp-3">
          <TodayTodo />
          <WatchTable />
          <LazyMount label="行业资金热力">
            <SectorHeatmap />
          </LazyMount>
        </div>
        <div className="flex min-w-0 flex-col gap-sp-3">
          <PremarketBrief />
          <LazyMount label="今日优先级">
            <TodayPriority />
          </LazyMount>
          <LazyMount label="优先决策">
            <PriorityDecisions />
          </LazyMount>
          <LazyMount label="市场宽度">
            <MarketBreadth />
          </LazyMount>
          <LazyMount label="持仓新闻">
            <HoldingsNews />
          </LazyMount>
          <LazyMount label="近期研报">
            <RecentReports />
          </LazyMount>
        </div>
      </div>

      <LazyMount label="市场快讯">
        <MarketTape />
      </LazyMount>
    </div>
  );
}
