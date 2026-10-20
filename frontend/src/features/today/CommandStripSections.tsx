import type { NavigateFunction } from "react-router-dom";
import { WifiOff } from "lucide-react";
import { Num, priceTone } from "@/components/ui/Num";
import { Dot } from "@/components/ui/Badge";
import { quoteStatusPresentation } from "@/api/quoteStatus";
import type { RealtimeQuote } from "@/api/quote-center";
import type { MarketSessionState } from "@/lib/session";
import { INDICES } from "./indices";

interface QuoteContext {
  now: Date;
  session: MarketSessionState;
}

export function CommandStripHeader({ live }: { live: boolean }) {
  return (
    <div className="flex items-center justify-between gap-sp-2">
      <div className="flex shrink-0 items-center gap-sp-2">
        <Dot tone={live ? "live" : "neutral"} pulse={live} />
        <span className="whitespace-nowrap text-xs font-semibold tracking-wider text-on-dark-2">
          {live ? "实时大盘" : "大盘行情"}
        </span>
      </div>
      <span className="num hidden text-[11px] text-on-dark-3 sm:inline">
        腾讯行情 · 约 5 秒刷新 · 滑动查看更多 ›
      </span>
      <span className="num text-[11px] text-on-dark-3 sm:hidden">
        滑动查看更多 ›
      </span>
    </div>
  );
}

function QuoteUnavailable({
  error,
  navigate,
}: {
  error: boolean;
  navigate: NavigateFunction;
}) {
  return (
    <div className="flex items-center gap-sp-3 rounded-card bg-dark-hover px-sp-4 py-sp-4">
      <WifiOff size={16} className="shrink-0 text-on-dark-3" aria-hidden />
      <div className="flex min-w-0 flex-col gap-sp-1">
        <span className="text-sm text-on-dark-2">
          {error ? "实时指数行情异常" : "实时指数暂无数据"}
        </span>
        <span className="text-[11px] text-on-dark-3">
          实时行情源可能停用或非交易时段未更新;数据源状态见 运维 →
          数据同步,恢复后自动续播。
        </span>
      </div>
      <button
        type="button"
        onClick={() => navigate("/ops")}
        className="ml-auto shrink-0 text-[11px] text-on-dark-3 hover:text-on-dark-2"
      >
        查看数据源 ›
      </button>
    </div>
  );
}

function IndexQuoteCard({
  index,
  quote,
  context,
  navigate,
}: {
  index: (typeof INDICES)[number];
  quote?: RealtimeQuote;
  context: QuoteContext;
  navigate: NavigateFunction;
}) {
  const status = quoteStatusPresentation(quote?.status, quote?.price, {
    ...context,
    quoteTime: quote?.quote_time,
  });
  return (
    <button
      type="button"
      onClick={() => navigate("/market")}
      className="flex w-[176px] shrink-0 flex-col gap-sp-2 rounded-card bg-dark-hover p-sp-4 text-left transition-colors hover:bg-dark active:bg-dark"
    >
      <div className="flex items-center justify-between gap-sp-2">
        <span className="text-[13px] text-on-dark-2">{index.name}</span>
        {quote && !status.live ? (
          <span className="flex items-center gap-sp-1 text-[10px] text-on-dark-3">
            <Dot tone="neutral" /> {status.label}
          </span>
        ) : (
          <Num
            value={index.code}
            kind="code"
            className="text-[10px] text-on-dark-3"
          />
        )}
      </div>
      <Num
        value={status.showValues ? (quote?.price ?? null) : null}
        kind="price"
        tone={priceTone(status.showValues ? quote?.pct_chg : null)}
        sig
        className="text-[28px] font-bold leading-none"
      />
      <div className="flex items-center justify-between">
        <Num
          value={status.showValues ? (quote?.chg ?? null) : null}
          kind="price"
          tone="auto"
          sig
          className="text-xs"
        />
        <Num
          value={status.showValues ? (quote?.pct_chg ?? null) : null}
          kind="pct"
          pctMode="percent"
          tone="auto"
          sig
          className="text-xs font-semibold"
        />
      </div>
    </button>
  );
}

export function IndexQuoteRail({
  quotes,
  context,
  displayable,
  settled,
  error,
  navigate,
}: {
  quotes: Record<string, RealtimeQuote | undefined>;
  context: QuoteContext;
  displayable: boolean;
  settled: boolean;
  error: boolean;
  navigate: NavigateFunction;
}) {
  if (!displayable && settled)
    return <QuoteUnavailable error={error} navigate={navigate} />;
  return (
    <div className="flex gap-sp-3 overflow-x-auto pb-sp-1">
      {INDICES.map((index) => (
        <IndexQuoteCard
          key={index.code}
          index={index}
          quote={quotes[index.code]}
          context={context}
          navigate={navigate}
        />
      ))}
    </div>
  );
}
