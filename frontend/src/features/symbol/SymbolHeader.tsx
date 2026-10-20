import { RefreshCw } from "lucide-react";
import { Card, CardBody } from "@/components/data/Card";
import { Num, priceTone } from "@/components/ui/Num";
import { Badge, Dot } from "@/components/ui/Badge";
import { Button } from "@/components/ui/Button";
import { StatCell } from "@/components/data/StatCell";
import { SourceBadge } from "@/components/data/SourceBadge";
import { formatCode } from "@/lib/format";
import { useQuote, type RealtimeQuote } from "@/api/quote-center";
import { useRiskScore, useValuationVerdict, useStockInfo, useAnalyzeStock, useValuationPercentile } from "@/api/hooks/symbol";
import { useStageByCode } from "@/api/hooks/watchlist";
import { LifecycleBadge } from "@/components/data/LifecycleBadge";
import { valuationBadgeTone } from "@/lib/valuationTone";
import { riskBadgeTone } from "@/lib/riskTone";
import { AsyncTaskConflictNotice } from "@/components/data/AsyncTaskConflictNotice";
import { quoteStatusPresentation } from "@/api/quoteStatus";
import { SymbolFollowButton } from "./SymbolFollowButton";
import { SymbolAnalysisFailureNotice } from "./SymbolAnalysisFailureNotice";
import { useMarketClock } from "@/lib/marketClock";

function SymbolReadingBars({ quote, peg, divYield }: { quote?: RealtimeQuote; peg?: number | null; divYield?: number | null }) {
  return (
    <>
      {/* A1 reading bars 行1:交易统计(绝对价/量 → 中性色,非涨跌方向、禁 tone) */}
      <div className="grid grid-cols-2 gap-sp-4 border-t border-hairline pt-sp-3 sm:grid-cols-3 lg:grid-cols-5">
        <StatCell label="今开" value={<Num value={quote?.open ?? null} kind="price" className="text-base" />} />
        <StatCell label="最高" value={<Num value={quote?.high ?? null} kind="price" className="text-base" />} />
        <StatCell label="最低" value={<Num value={quote?.low ?? null} kind="price" className="text-base" />} />
        <StatCell label="昨收" value={<Num value={quote?.pre_close ?? null} kind="price" className="text-base" />} />
        <StatCell label="成交量" value={<Num value={quote?.volume ?? null} kind="large" className="text-base" />} />
      </div>
      {/* A1 reading bars 行2:估值统计;§2.3 PE/PB 裸比率中性,不随 verdict 上涨跌色。 */}
      <div className="grid grid-cols-2 gap-sp-4 sm:grid-cols-3 lg:grid-cols-5">
        <StatCell label="PE-TTM" value={<Num value={quote?.pe_ttm ?? null} kind="plain" digits={2} className="text-base" />} />
        <StatCell label="PEG" value={<Num value={peg ?? null} kind="plain" digits={2} className="text-base" />} />
        <StatCell label="PB" value={<Num value={quote?.pb ?? null} kind="plain" digits={2} className="text-base" />} />
        <StatCell label="股息率" value={divYield != null ? <Num value={divYield} kind="pct" pctMode="percent" signed={false} className="text-base" /> : <span className="text-base text-meta">待后端</span>} />
        <StatCell label="总市值" value={<Num value={quote?.total_mv ?? null} kind="large" className="text-base" />} />
      </div>
    </>
  );
}

/** Z1 个股头(PAGESPEC §2 `.dc 2192-2241`):名称/代码/行业 + 大号变色价 + 风险/估值带标签行 + 两行 reading bars。 */
export function SymbolHeader({ code }: { code: string }) {
  const q = useQuote(code);
  const risk = useRiskScore(code);
  const val = useValuationVerdict(code);
  const info = useStockInfo(code);
  const analyze = useAnalyzeStock(code);
  const pct = useValuationPercentile(code);
  const clock = useMarketClock();

  const v = val.data;
  // P2-C:股息率 ← valuation-percentile.percentiles.dv_ttm.current(补真值,quote 无该字段);无源仍占位。
  const divYield = pct.data?.percentiles?.dv_ttm?.current ?? null;
  const industry = info.data?.industry ?? info.data?.sw_industry_l1 ?? null;
  const stages = useStageByCode();
  const quoteStatus = quoteStatusPresentation(q?.status, q?.price, {
    quoteTime: q?.quote_time,
    now: new Date(clock.nowMs),
    session: clock.session,
  });
  const displayQuote = quoteStatus.showValues ? q : undefined;

  return (
    <Card elev={2} className="shadow-elev-focus">
      <CardBody className="flex flex-col gap-sp-4">
        <div className="flex flex-wrap items-start justify-between gap-sp-4">
          <div className="flex flex-col gap-sp-2">
            {/* A3 行业标签;FE-4:生命周期徽标(唯一源 watchlist·K-2 只读;不在池不渲=未进生命周期,诚实) */}
            <div className="flex items-center gap-sp-2">
              <h1 className="text-xl font-semibold text-primary">{q?.name ?? formatCode(code)}</h1>
              <Num value={code} kind="code" className="text-sm text-meta" />
              {industry ? <Badge tone="neutral">{industry}</Badge> : null}
              <LifecycleBadge stage={stages.get(code)} />
            </div>
            <div className="flex items-baseline gap-sp-3">
              <Num value={displayQuote?.price ?? null} kind="price" tone={priceTone(displayQuote?.pct_chg)} sig className="text-[44px] font-bold leading-none" />
              <Num value={displayQuote?.chg ?? null} kind="price" tone="auto" className="text-sm" />
              <Num value={displayQuote?.pct_chg ?? null} kind="pct" pctMode="percent" tone="auto" className="text-sm font-semibold" />
              <span className="flex items-center gap-sp-1 text-xs text-meta">
                <Dot tone={quoteStatus.live ? "live" : "neutral"} pulse={quoteStatus.pulse} /> {quoteStatus.label}
              </span>
            </div>
            {/* A2 风险/估值带标签行(下移 + 变色) */}
            <div className="flex flex-wrap items-center gap-sp-2 text-xs">
              <span className="text-meta">风险评分</span>
              {risk.data?.score != null ? <Num value={risk.data.score} kind="plain" className="text-secondary" /> : null}
              {risk.data?.grade ? <Badge tone={riskBadgeTone(risk.data.grade)}>{risk.data.grade}</Badge> : <span className="text-meta">—</span>}
              {/* §2.3 估值色红线:verdict 走状态语义(偏贵=warn/低估=info/合理=中性),锚偏离中性——估值维度零涨跌色。 */}
              <span className="ml-sp-2 text-meta">估值</span>
              {v?.verdict ? <Badge tone={valuationBadgeTone(v.verdict)}>{v.verdict}</Badge> : <span className="text-meta">—</span>}
              {v?.anchor_deviation_pct != null ? (
                <span className="text-meta">锚偏离 <Num value={v.anchor_deviation_pct} kind="pct" pctMode="percent" /></span>
              ) : null}
            </div>
          </div>
          <div className="flex items-center gap-sp-2">
            <SymbolFollowButton tsCode={code} stockName={q?.name ?? info.data?.name} />
            <Button variant="primary" size="sm" disabled={analyze.isPending} onClick={() => analyze.mutate()}>
              <RefreshCw size={14} aria-hidden /> {analyze.isPending ? "分析中…" : "重新分析"}
            </Button>
          </div>
        </div>
        <AsyncTaskConflictNotice conflict={analyze.conflict} />
        <SymbolAnalysisFailureNotice message={analyze.failureMessage} />

        <SymbolReadingBars quote={displayQuote} peg={v?.peg} divYield={divYield} />
        <SourceBadge label="腾讯行情 + 估值/风险引擎" endpoint="/quote/realtime · /analytics/stocks/{code}/*" />
      </CardBody>
    </Card>
  );
}
