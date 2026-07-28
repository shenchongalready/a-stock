import { Card, CardBody } from "@/components/data/Card";
import { SectorDigestSection, PremarketProvenance } from "./PremarketBrief";
import { premarketBriefDegradedFixture, premarketBriefFixture } from "@/api/msw/fixtures";
import type { ReportDetail, SectorDigest } from "@/api/schemas/reports";
import { reportDetailSchema } from "@/api/schemas/reports";

/**
 * FE-047 五态覆盖全景 + FE-046 空态两态 + FE-049 双徽标。
 * WithDigests = 12 结构赛道恒有一条(ready 块 + 灰态/警报紧凑行·**非 ready 不隐藏**)
 * + 顶部双覆盖率 + llm_omitted 警报;空态两文案必须可区分(空态诚实红线)。
 */
const digests = premarketBriefFixture.sector_digests as SectorDigest[];
const meta = premarketBriefFixture.sector_digests_meta as ReportDetail["sector_digests_meta"];

const Wrap = ({ children }: { children: React.ReactNode }) => (
  <div className="max-w-xl">
    <Card>
      <CardBody className="flex flex-col gap-sp-3">
        <span className="text-sm font-semibold text-primary">AI 盘前简报(尾部)</span>
        {children}
      </CardBody>
    </Card>
  </div>
);

/** 五态全景:12 赛道全扫(4 ready 正常块 + 弃权/证据不足灰行 + llm_omitted 警报徽标 + 引用校验未过)+ 双覆盖率行。 */
export const WithDigests = () => (
  <Wrap>
    <SectorDigestSection digests={digests} meta={meta} />
  </Wrap>
);

/** 空数组 + meta 正常(degraded:false):存量旧报告投影——「今日无达标赛道简报」,非降级文案。 */
export const EmptyDigests = () => (
  <Wrap>
    <SectorDigestSection digests={[]} meta={{ degraded: false, degrade_reasons: [] }} />
  </Wrap>
);

/** 空数组 + degraded:总失败兜底态；reason 原文在 schema 边界丢弃，只显 stage 固定类别。 */
export const DegradedDigests = () => (
  <Wrap>
    <SectorDigestSection
      digests={[]}
      meta={reportDetailSchema.parse(premarketBriefDegradedFixture).sector_digests_meta}
    />
  </Wrap>
);

/** FE-049 双徽标:系统公共 vs 个人账户 + 时间口径(行情=昨收上一交易日·新闻截至时刻);null 键不渲不造。 */
export const ProvenanceBadges = () => (
  <div className="flex max-w-xl flex-col gap-sp-3">
    <PremarketProvenance
      dates={{ report_date: "2026-06-26", market_data_as_of: "2026-06-25", news_cutoff_at: "2026-06-26T07:30:00+08:00" }}
      scope="system"
    />
    <PremarketProvenance
      dates={{ report_date: "2026-06-26", market_data_as_of: null, news_cutoff_at: "2026-06-26T07:30:00+08:00" }}
      scope="user"
    />
  </div>
);
