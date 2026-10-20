import { Card, CardBody, SectionHeader } from "@/components/data/Card";
import { EmptyState } from "@/components/ui/DataBlock";
import { MappingRow } from "./ChainMappingBlock";
import { chainMappingsFixture } from "@/api/msw/symbol-fixtures";
import type { ChainMappingItem } from "@/api/schemas/mapping";

/**
 * FE-5 产业链映射子块(K-4)三态:全量(stats T+1 + 双引用)/ 无验证统计(诚实「待计算」)/ 空态。
 * fixture 即 CONTRACT-FINAL 真态镜像。
 */
const items = chainMappingsFixture.items as ChainMappingItem[];

const Wrap = ({ children }: { children: React.ReactNode }) => (
  <div className="max-w-2xl">
    <Card>
      <SectionHeader title="产业链映射" meta={<span className="text-xs text-meta">经济先验 + 事件研究验证</span>} />
      <CardBody className="py-sp-1">{children}</CardBody>
    </Card>
  </div>
);

/** 全量:直接档(0.85)+ T+1 投影统计 + 互动易/公告双引用。 */
export const FullRow = () => (
  <Wrap>
    <ul>
      <MappingRow m={items[0]} />
    </ul>
  </Wrap>
);

/** 无验证统计(validation_stats=null):间接档 + 「验证统计待计算」诚实降级 + 新闻共现引用。 */
export const NoStatsRow = () => (
  <Wrap>
    <ul>
      <MappingRow m={items[1]} />
    </ul>
  </Wrap>
);

/** 样本不足:n<5 按后端门槛标低置信，且不显示不存在的 t 值。 */
export const InsufficientRow = () => (
  <Wrap>
    <ul>
      <MappingRow m={items[2]} />
    </ul>
  </Wrap>
);

/** 空态:无带引用的 ACTIVE 映射(无引用不渲断言)。 */
export const EmptyMappings = () => (
  <Wrap>
    <EmptyState title="暂无产业链映射" description="该标的尚无带引用的有效映射（无引用不渲断言）" />
  </Wrap>
);
