import { DataBlock, EmptyState } from "@/components/ui/DataBlock";
import { usePortfolioValuation, useIndustryExposure, usePortfolioValuationPercentile } from "@/api/hooks/portfolio";
import type { PortfolioValuation as PV } from "@/api/schemas/portfolio";
import { IndustryExposureCard, PortfolioValuationSummary } from "./PortfolioValuationView";

/** pfValuation(PAGESPEC §4 `.dc 1213`):暗色估值 4 格(中位聚合)+ 组合估值分位(FE-CONSUME-001 c)+ 估值分布 + 行业暴露。 */
export function PortfolioValuation({ accountId }: { accountId?: string }) {
  const q = usePortfolioValuation(accountId ? { account_id: accountId } : undefined);
  const exp = useIndustryExposure(accountId ? { account_id: accountId } : undefined);
  const pctile = usePortfolioValuationPercentile(accountId ? { account_id: accountId } : undefined);
  return (
    <div className="flex flex-col gap-sp-3">
      <DataBlock query={q} isEmpty={(d: PV) => d.details.length === 0} empty={<EmptyState title="暂无估值数据" />} errorMessage="组合估值读取失败">
        {(data) => <PortfolioValuationSummary data={data} percentile={pctile} />}
      </DataBlock>
      <IndustryExposureCard exposure={exp} />
    </div>
  );
}
