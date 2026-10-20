import { Badge, Dot } from "@/components/ui/Badge";
import { Card, CardBody, SectionHeader } from "@/components/data/Card";
import { quoteStatusPresentation } from "@/api/quoteStatus";
import { SymbolFollowButtonView } from "./SymbolFollowButton";

const QUOTE_STATES = ["OK", "SUSPENDED", "NOT_FOUND", "ERROR:UPSTREAM_TIMEOUT", "VENDOR_NEW_STATE"];
const FIXED_OPEN = new Date("2026-07-20T14:59:30+08:00");

export const QuoteStates = () => (
  <Card className="max-w-2xl">
    <SectionHeader title="报价权威状态" meta="OK + 当前窗口才标实时并脉冲" />
    <CardBody className="grid grid-cols-1 gap-sp-3 sm:grid-cols-2">
      {QUOTE_STATES.map((status) => {
        const view = quoteStatusPresentation(status, 10, {
          now: FIXED_OPEN,
          session: "open",
          quoteTime: "2026-07-20T14:59:00",
        });
        return (
          <div key={status} className="flex items-center justify-between rounded-card border border-line bg-card p-sp-3">
            <code className="text-xs text-secondary">{status}</code>
            <Badge tone={view.live ? "live" : "neutral"}>
              <Dot tone={view.live ? "live" : "neutral"} pulse={view.pulse} /> {view.label}
            </Badge>
          </div>
        );
      })}
    </CardBody>
  </Card>
);

export const FollowStates = () => (
  <Card className="max-w-2xl">
    <SectionHeader title="关注闭环" meta="取消关注须二次确认" />
    <CardBody className="flex flex-wrap items-center gap-sp-3">
      <SymbolFollowButtonView isFollowed={false} onFollow={() => {}} onUnfollow={() => {}} />
      <SymbolFollowButtonView isFollowed onFollow={() => {}} onUnfollow={() => {}} />
      <SymbolFollowButtonView isFollowed={false} isLoading onFollow={() => {}} onUnfollow={() => {}} />
      <SymbolFollowButtonView isFollowed={false} isPending onFollow={() => {}} onUnfollow={() => {}} />
      <SymbolFollowButtonView isFollowed isPending onFollow={() => {}} onUnfollow={() => {}} />
    </CardBody>
  </Card>
);
