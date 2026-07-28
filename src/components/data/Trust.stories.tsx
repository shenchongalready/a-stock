import { SourceBadge } from "./SourceBadge";
import { FreshnessBadge } from "./FreshnessBadge";
import { ConfidenceMeter } from "./ConfidenceMeter";
import { CitationChip } from "./CitationChip";
import { Badge, Dot } from "@/components/ui/Badge";

const Frame = ({ children }: { children: React.ReactNode }) => (
  <div className="flex w-96 flex-col gap-sp-3 rounded-card border border-line bg-card p-sp-4">{children}</div>
);

export const Provenance = () => (
  <Frame>
    <SourceBadge label="Wind · 策略引擎" endpoint="/quote/realtime" />
    <FreshnessBadge at={new Date(Date.now() - 45_000).toISOString()} />
    <FreshnessBadge at={new Date(Date.now() - 5 * 60_000).toISOString()} staleMs={60_000} />
  </Frame>
);

export const Confidence = () => (
  <Frame>
    <ConfidenceMeter value={0.82} />
    <ConfidenceMeter value={0.5} />
    <ConfidenceMeter value={0.18} />
    <ConfidenceMeter value={null} />
  </Frame>
);

export const Citations = () => (
  <Frame>
    <div className="flex flex-wrap gap-sp-1">
      <CitationChip citation={{ title: "2024 年报:营收同比 +18%" }} />
      <CitationChip citation={{ source: "上交所公告", kind: "announcement" }} />
      <CitationChip citation={{ news_id: 123, title: "北向资金净买入居首居首居首居首居首" }} />
    </div>
  </Frame>
);

export const Badges = () => (
  <Frame>
    <div className="flex flex-wrap items-center gap-sp-2">
      <Badge tone="bull">涨停</Badge>
      <Badge tone="bear">跌停</Badge>
      <Badge tone="brand">加仓</Badge>
      <Badge tone="neutral">复盘</Badge>
      <Badge tone="live">
        <Dot tone="live" pulse /> LIVE
      </Badge>
    </div>
  </Frame>
);

/* ── Ladle 铺底:主题敏感件的深色卡(bg-dark)基线——浅色主题里即存在的 on-dark 场景, ──
   ── 非全站暗主题(除 lifecycle 外 token 尚无 [data-theme=dark] 覆盖,不假装有)。 ── */

const DarkFrame = ({ children }: { children: React.ReactNode }) => (
  <div className="flex w-96 flex-col gap-sp-3 rounded-card bg-dark p-sp-4 text-on-dark">{children}</div>
);

export const BadgesOnDark = () => (
  <DarkFrame>
    <div className="flex flex-wrap items-center gap-sp-2">
      <Badge tone="bull">涨停</Badge>
      <Badge tone="bear">跌停</Badge>
      <Badge tone="brand">加仓</Badge>
      <Badge tone="neutral">复盘</Badge>
      <Badge tone="live">
        <Dot tone="live" pulse /> LIVE
      </Badge>
    </div>
  </DarkFrame>
);

export const ConfidenceOnDark = () => (
  <DarkFrame>
    <ConfidenceMeter value={0.82} onDark />
    <ConfidenceMeter value={0.5} onDark />
    <ConfidenceMeter value={null} onDark />
  </DarkFrame>
);
