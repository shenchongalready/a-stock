import { Card, SectionHeader, CardBody } from "@/components/data/Card";
import { DataBlock, EmptyState } from "@/components/ui/DataBlock";
import { SourceBadge } from "@/components/data/SourceBadge";
import { Badge } from "@/components/ui/Badge";
import { Num } from "@/components/ui/Num";
import { CitationChip } from "@/components/data/CitationChip";
import { useChainMappings } from "@/api/hooks/symbol";
import type { ChainMappingItem } from "@/api/schemas/mapping";
import { evidenceRefToCitation, strengthLevel } from "./mappingView";

/**
 * FE-5「产业链映射」子块(个股证据·事件 tab;K-4 `GET /analytics/stocks/{ts_code}/chain-mappings`):
 * topic/节点/relation + 消费档 + 验证统计(投影,`horizon` 标实际窗口防 fallback 语义漂移)+ evidence CitationChip 溯源。
 * 铁律:**无引用不渲染断言**——evidence_refs 空的映射行整行不渲;stats=null 诚实「验证统计待计算」;仅 ACTIVE(后端已滤)。
 */
export function ChainMappingBlock({ code }: { code: string }) {
  const q = useChainMappings(code);
  return (
    <Card>
      <SectionHeader
        title="产业链映射"
        meta={<span className="text-xs text-meta">经济先验 + 事件研究验证 · 引用可回放</span>}
        action={<SourceBadge label="产业链映射" endpoint="/analytics/stocks/{ts_code}/chain-mappings" />}
      />
      <CardBody className="py-sp-1">
        <DataBlock
          query={q} skeletonHeight={160}
          isEmpty={(d) => d.items.filter((m) => m.evidence_refs.length > 0).length === 0}
          empty={<EmptyState title="暂无产业链映射" description="该标的尚无带引用的有效映射（无引用不渲断言）" />}
        >
          {(data) => (
            <ul className="divide-y divide-hairline">
              {data.items
                .filter((m) => m.evidence_refs.length > 0)
                .map((m, i) => (
                  <MappingRow key={String(m.mapping_id ?? i)} m={m} />
                ))}
            </ul>
          )}
        </DataBlock>
      </CardBody>
    </Card>
  );
}

/** 单映射行(纯 props,story 可渲)。 */
export function MappingRow({ m }: { m: ChainMappingItem }) {
  const level = strengthLevel(m.relation_strength);
  const stats = m.validation_stats;
  // 后端 validation_stats 当前未投影 verdict；唯一可诚实直判的是服务常量 MIN_SAMPLES=5。
  // 其余 validated/not_significant/DEMOTED 不从 t/hit_ratio 反推，避免前端复制后端判定口径。
  const insufficient = stats?.sample_n != null && stats.sample_n < 5;
  return (
    <li className="flex flex-col gap-sp-2 py-sp-3">
      <div className="flex flex-wrap items-center gap-sp-2">
        <span className="text-sm font-medium text-primary">{m.topic ?? "—"}</span>
        {m.node ? <span className="text-xs text-secondary">· {m.node}</span> : null}
        {m.relation_type ? <Badge tone="neutral">{m.relation_type}</Badge> : null}
        {level ? <Badge tone={level.tone}>{level.label}</Badge> : null}
        {insufficient ? <Badge tone="warn">样本不足 · 低置信</Badge> : null}
        {m.relation_strength != null ? <Num value={m.relation_strength} kind="plain" digits={2} className="text-xs text-meta" /> : null}
      </div>
      {stats ? (
        <div className="flex flex-wrap items-center gap-sp-4 text-xs">
          <span className="text-meta">
            验证<span className="ml-1 text-secondary">{stats.horizon ?? "—"}</span>
          </span>
          <span className="flex items-center gap-sp-1 text-meta">
            样本 <Num value={stats.sample_n ?? null} kind="int" className="text-xs" />
          </span>
          <span className="flex items-center gap-sp-1 text-meta">
            {/* 命中率非涨跌量,去正号(signed=false)。 */}
            命中率 <Num value={stats.hit_ratio ?? null} kind="pct" pctMode="ratio" signed={false} className="text-xs" />
          </span>
          {!insufficient ? (
            <span className="flex items-center gap-sp-1 text-meta">
              t 值 <Num value={stats.t_stat ?? null} kind="plain" digits={2} className="text-xs" />
            </span>
          ) : null}
        </div>
      ) : (
        // 诚实降级:源 JSONB 全缺 → 不编数字。
        <span className="text-xs text-meta">验证统计待计算(事件研究窗口未回填)</span>
      )}
      <div className="flex flex-wrap gap-sp-1">
        {m.evidence_refs.map((ref, j) => {
          const c = evidenceRefToCitation(ref);
          return <CitationChip key={`${String(ref.ref_id ?? j)}-${ref.kind ?? ""}`} citation={c} />;
        })}
      </div>
    </li>
  );
}
