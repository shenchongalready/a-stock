import { Card, CardBody } from "@/components/data/Card";
import { announcementInsightSchema } from "@/api/schemas/symbol";
import { reportDetailSchema } from "@/api/schemas/reports";
import { announcementInsightsFixture } from "@/api/msw/symbol-fixtures";
import { premarketBriefDegradedFixture } from "@/api/msw/fixtures";
import { publicProviderError } from "@/lib/publicError";
import { AnnouncementInsightList } from "./EventTab";
import { FundFlowUnavailable } from "./FundTab";
import { SectorDigestSection } from "@/features/today/PremarketBrief";

const announcements = announcementInsightsFixture.map((row) => announcementInsightSchema.parse(row));
const degraded = reportDetailSchema.parse(premarketBriefDegradedFixture);

/** FE-AUDIT-017B：业务公告指标 + 两类固定降级摘要；无 parser/error 技术详情。 */
export const States = () => (
  <div className="grid max-w-5xl grid-cols-1 gap-sp-4 lg:grid-cols-2">
    <Card>
      <CardBody className="flex flex-col gap-sp-2">
        <h2 className="text-sm font-semibold text-primary">公告洞察</h2>
        <AnnouncementInsightList rows={announcements} />
      </CardBody>
    </Card>
    <div className="flex flex-col gap-sp-4">
      <Card>
        <CardBody>
          <FundFlowUnavailable reason={publicProviderError("provider timeout") ?? "数据源暂时不可用"} />
        </CardBody>
      </Card>
      <Card>
        <CardBody>
          <SectorDigestSection digests={[]} meta={degraded.sector_digests_meta} />
        </CardBody>
      </Card>
    </div>
  </div>
);
