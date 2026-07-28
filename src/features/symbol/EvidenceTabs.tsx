import { Card, SectionHeader, CardBody } from "@/components/data/Card";
import { Tabs } from "@/components/ui/Tabs";
import { SourceBadge } from "@/components/data/SourceBadge";
import { FundTab } from "./evidence/FundTab";
import { ValuationTab } from "./evidence/ValuationTab";
import { FundamentalTab } from "./evidence/FundamentalTab";
import { FactorTab } from "./evidence/FactorTab";
import { PeerTab } from "./evidence/PeerTab";
import { EventTab } from "./evidence/EventTab";
import { NewsTab } from "./evidence/NewsTab";

/** Z4 证据 7 tab(PAGESPEC §2 `.dc 2313-2498`,批2 双栏复栏)。各 tab 仅激活时挂载、拆 evidence/ 子件保持本文件精简。 */
export function EvidenceTabs({ code }: { code: string }) {
  return (
    <Card>
      <SectionHeader title="证据" meta={<SourceBadge label="多源证据" />} />
      <CardBody>
        <Tabs
          items={[
            { value: "fund", label: "资金", content: <FundTab code={code} /> },
            { value: "val", label: "估值", content: <ValuationTab code={code} /> },
            { value: "fundamental", label: "基本面", content: <FundamentalTab code={code} /> },
            { value: "factor", label: "因子", content: <FactorTab code={code} /> },
            { value: "peer", label: "行业对标", content: <PeerTab code={code} /> },
            { value: "event", label: "事件公告", content: <EventTab code={code} /> },
            { value: "news", label: "新闻研报", content: <NewsTab code={code} /> },
          ]}
        />
      </CardBody>
    </Card>
  );
}
