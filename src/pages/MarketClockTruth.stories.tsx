import { quoteStatusPresentation } from "@/api/quoteStatus";
import { Card, CardBody, SectionHeader } from "@/components/data/Card";
import { Badge, Dot } from "@/components/ui/Badge";
import { Num } from "@/components/ui/Num";
import { TodaySessionStatus } from "./TodayPage";

const FIXED_PRICE = 3287.41;
const OPEN = quoteStatusPresentation("OK", FIXED_PRICE, {
  now: new Date("2026-07-20T14:59:30+08:00"),
  session: "open",
  quoteTime: "2026-07-20T14:59:00",
});
const CLOSED = quoteStatusPresentation("OK", FIXED_PRICE, {
  now: new Date("2026-07-20T15:00:00+08:00"),
  session: "after-hours",
  quoteTime: "2026-07-20T14:59:00",
});

export const SessionAndQuote = () => (
  <Card className="max-w-2xl">
    <SectionHeader title="市场边界真态" meta="固定 14:59 → 15:00" />
    <CardBody className="grid grid-cols-1 gap-sp-3 sm:grid-cols-2">
      {[
        { title: "14:59 当前窗口", session: "open" as const, quote: OPEN },
        { title: "15:00 收盘冻结", session: "after-hours" as const, quote: CLOSED },
      ].map(({ title, session, quote }) => (
        <div key={title} className="flex flex-col gap-sp-3 rounded-card border border-line bg-card p-sp-4">
          <span className="text-sm font-medium text-primary">{title}</span>
          <TodaySessionStatus session={session} />
          <div className="flex items-center justify-between gap-sp-3">
            <Num value={FIXED_PRICE} kind="price" className="text-xl font-semibold" />
            <Badge tone={quote.live ? "live" : "neutral"}>
              <Dot tone={quote.live ? "live" : "neutral"} pulse={quote.pulse} /> {quote.label}
            </Badge>
          </div>
        </div>
      ))}
    </CardBody>
  </Card>
);
