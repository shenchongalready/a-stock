import { Card, CardBody, SectionHeader } from "@/components/data/Card";
import { EmptyState } from "@/components/ui/DataBlock";
import { PoolSection } from "./CandidatePool";
import type { WatchlistRow } from "@/api/schemas/watchlist";
import type { RealtimeQuote } from "@/api/quote-center";

/**
 * FE-2 候选池区块(D-7 通栏密表):三组段(LifecycleBadge+计数)+ 来源徽标 + note 行内编辑 + 归档。
 * quotes 为纯 props(story 静态演示;真页走 QuoteCenter)。
 */
const noop = () => undefined;

const rows: Record<string, WatchlistRow[]> = {
  CANDIDATE: [
    { id: 1, ts_code: "600519.SH", stock_name: "贵州茅台", stage: "CANDIDATE", source: "MANUAL", note: "高股息池核心", created_at: "2026-06-20" } as WatchlistRow,
    { id: 3, ts_code: "601012.SH", stock_name: "隆基绿能", stage: "CANDIDATE", source: "EVENT", created_at: "2026-06-22" } as WatchlistRow,
  ],
  VERIFYING: [
    { id: 2, ts_code: "300750.SZ", stock_name: "宁德时代", stage: "VERIFYING", source: "SCREENER", note: "NL 圈选一批", stage_changed_at: "2026-07-04" } as WatchlistRow,
  ],
  VERIFIED: [
    { id: 4, ts_code: "000333.SZ", stock_name: "美的集团", stage: "VERIFIED", source: "THEME", note: "九段研判已过", stage_changed_at: "2026-07-05" } as WatchlistRow,
  ],
};

const quotes: Record<string, RealtimeQuote | undefined> = {
  "600519.SH": { ts_code: "600519.SH", price: 1724.5, pct_chg: 2.45 } as RealtimeQuote,
  "300750.SZ": { ts_code: "300750.SZ", price: 268.4, pct_chg: -1.12 } as RealtimeQuote,
};

const Wrap = ({ children }: { children: React.ReactNode }) => (
  <div className="max-w-3xl">
    <Card>
      <SectionHeader title="候选池" />
      <CardBody className="py-sp-1">{children}</CardBody>
    </Card>
  </div>
);

/** 三组段:来源徽标(手动/事件/选股/主题)、报价缺失显 —(诚实)、归档钮。 */
export const GroupedSections = () => (
  <Wrap>
    <div className="flex flex-col gap-sp-3">
      {(["CANDIDATE", "VERIFYING", "VERIFIED"] as const).map((s) => (
        <PoolSection key={s} stage={s} rows={rows[s]} quotes={quotes} onGo={noop} onArchive={noop} onNote={noop} />
      ))}
    </div>
  </Wrap>
);

/** 空池诚实空态(onboarding:指去三入口)。 */
export const EmptyPool = () => (
  <Wrap>
    <EmptyState kind="onboarding" title="暂无候选" description="去智能选股 / 事件链 / 主题赛道一键入池,发现自此有落地" />
  </Wrap>
);
