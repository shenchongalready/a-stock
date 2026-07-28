import { useEffect, useState } from "react";
import { useNavigate } from "react-router-dom";
import { Card, CardBody } from "@/components/data/Card";
import { useQuotes } from "@/api/quote-center";
import { isLivePricedQuote, quoteStatusPresentation } from "@/api/quoteStatus";
import { useAccountOverview } from "@/api/hooks/accounts";
import { INDICES, INDEX_CODES } from "./indices";
import { useMarketClock } from "@/lib/marketClock";
import { CommandStripHeader, IndexQuoteRail } from "./CommandStripSections";
import { PortfolioKpis } from "./CommandStripPortfolioSection";

/** 深色指令条:实时大盘指数轮播 + 我的组合 KPI(PAGESPEC §1 `.dc 121`)。 */
export function CommandStrip() {
  const navigate = useNavigate();
  const quotes = useQuotes(INDEX_CODES);
  const overview = useAccountOverview();
  const clock = useMarketClock();
  const quoteContext = { now: new Date(clock.nowMs), session: clock.session };
  const o = overview.data;
  // A4:指数全无数据 → 显数据源状态说明,不摆一排哑元「—」。
  // QuoteCenter 无加载信号 → settled = 首个报价到达或 5s 超时(防首拍误闪说明块)。
  const hasResponse = INDICES.some((idx) => quotes[idx.code] != null);
  const anyLiveQuote = INDICES.some((idx) =>
    isLivePricedQuote(quotes[idx.code], quoteContext),
  );
  const anyDisplayableQuote = INDICES.some((idx) => {
    const quote = quotes[idx.code];
    return quoteStatusPresentation(quote?.status, quote?.price, {
      ...quoteContext,
      quoteTime: quote?.quote_time,
    }).showValues;
  });
  const hasQuoteError = INDICES.some((idx) => {
    const quote = quotes[idx.code];
    return (
      quote != null &&
      quoteStatusPresentation(quote.status, quote.price, {
        ...quoteContext,
        quoteTime: quote.quote_time,
      }).kind === "error"
    );
  });
  const [settled, setSettled] = useState(false);
  useEffect(() => {
    if (hasResponse) {
      setSettled(true);
      return;
    }
    const t = window.setTimeout(() => setSettled(true), 5000);
    return () => window.clearTimeout(t);
  }, [hasResponse]);

  return (
    <Card tone="dark" elev={2} className="shadow-elev-focus">
      <CardBody className="flex flex-col gap-sp-3">
        <CommandStripHeader live={anyLiveQuote} />
        <IndexQuoteRail
          quotes={quotes}
          context={quoteContext}
          displayable={anyDisplayableQuote}
          settled={settled}
          error={hasQuoteError}
          navigate={navigate}
        />
        <PortfolioKpis overview={o} navigate={navigate} />
      </CardBody>
    </Card>
  );
}
