import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { AddToPoolButton } from "./AddToPoolButton";

/**
 * FE-1「加入候选池」共用动作件:标准(单只/批量计数)、空选 disabled、compact(chip 旁 +)。
 * story 只呈现 idle/disabled 形态(mutation 不发请求)。
 */
const qc = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } });

export const Variants = () => (
  <QueryClientProvider client={qc}>
    <div className="flex w-96 flex-wrap items-center gap-sp-3 rounded-card border border-line bg-card p-sp-4">
      <AddToPoolButton items={[{ ts_code: "600519.SH", stock_name: "贵州茅台" }]} source="SCREENER" sourceRefId="PE<30 且 ROE>15%" />
      <AddToPoolButton
        items={[{ ts_code: "600519.SH" }, { ts_code: "300750.SZ" }, { ts_code: "601012.SH" }]}
        source="SCREENER"
        sourceRefId="PE<30 且 ROE>15%"
      />
      <AddToPoolButton items={[]} source="SCREENER" />
      <span className="inline-flex items-center gap-sp-1 rounded-chip bg-sunken px-sp-2 py-sp-1 text-xs text-primary">
        宁德时代 <span className="text-bull-text">利好</span>
      </span>
      <AddToPoolButton compact items={[{ ts_code: "300750.SZ", stock_name: "宁德时代" }]} source="EVENT" sourceRefId={7} />
    </div>
  </QueryClientProvider>
);
