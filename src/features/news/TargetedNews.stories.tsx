import { Card, CardBody, SectionHeader } from "@/components/data/Card";
import { Badge } from "@/components/ui/Badge";
import { SourceBadge } from "@/components/data/SourceBadge";
import { EmptyState } from "@/components/ui/DataBlock";
import { TargetedNewsList } from "./TargetedNews";
import { targetedNewsFixture } from "@/api/msw/today-fixtures";
import type { NewsRow } from "@/api/schemas/news";

/**
 * FE-7 P1 定向新闻小节(K-5):定向徽标 + 来源/新鲜度;空态=A-3 producer 未产时的诚实降级。
 */
const Wrap = ({ children }: { children: React.ReactNode }) => (
  <div className="max-w-xl">
    <Card>
      <SectionHeader title="持仓相关新闻" />
      <CardBody className="py-sp-1">
        <div className="flex items-center gap-sp-2 py-sp-1">
          <Badge tone="brand">定向</Badge>
          <SourceBadge label="定向新闻" endpoint="/news?match_method=targeted_fetch" />
        </div>
        {children}
      </CardBody>
    </Card>
  </div>
);

/**
 * 定向流(个股上下文 600519):行级强度档三态一屏——0.92→「确定关联」brand、
 * 0.86(它股链,按 code 过滤后本股无档)→ 无档、0.7→无档;来源+新鲜度照旧。
 */
export const TargetedFlow = () => <Wrap>{<TargetedNewsList rows={targetedNewsFixture as NewsRow[]} scope="600519.SH" />}</Wrap>;

/**
 * 今日持仓块形态(复审口径:**持仓 ∩ matched 交集** max + 锚标的):
 * 持仓={600519,300750}——行1 确定·贵州茅台(0.92 持仓内;非持仓五粮液 0.86 链被滤)、行2 提及·宁德时代、行3 0.7 无档。
 */
export const TargetedFlowToday = () => (
  <Wrap>{<TargetedNewsList rows={targetedNewsFixture as NewsRow[]} scope={new Set(["600519.SH", "300750.SZ"])} />}</Wrap>
);

/** 空态:定向抓取暂无新条目(诚实,不伪造)。 */
export const TargetedEmpty = () => (
  <Wrap>
    <EmptyState title="暂无定向新闻" description="候选池/持仓定向抓取暂无新条目" />
  </Wrap>
);
