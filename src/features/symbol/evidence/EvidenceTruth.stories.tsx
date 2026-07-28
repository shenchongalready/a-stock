import { Card, CardBody, SectionHeader } from "@/components/data/Card";
import { StatCell } from "@/components/data/StatCell";
import { Num } from "@/components/ui/Num";
import { Meter } from "@/components/ui/Meter";
import { SecondaryEvidenceState } from "./SecondaryEvidenceState";

export const PartialAndStale = () => (
  <div className="mx-auto grid w-full max-w-5xl grid-cols-1 gap-sp-4 p-sp-4 lg:grid-cols-2">
    <Card>
      <SectionHeader title="估值证据 · 副查询失败" />
      <CardBody className="flex flex-col gap-sp-3">
        <SecondaryEvidenceState
          label="估值分位"
          emptyMessage="暂无估值分位数据"
          isPending={false}
          isError
          hasUsableData={false}
          onRetry={() => undefined}
        />
        <div className="flex items-center gap-sp-3 border-b border-hairline py-sp-2">
          <span className="w-20 text-xs text-meta">PE-TTM</span>
          <Num value={28.4} kind="plain" className="w-16 text-right text-sm" />
          <Meter value={null} tone="neutral" className="h-1.5 flex-1" />
          <span className="w-12 text-right text-xs text-meta">—</span>
        </div>
        <p className="text-xs text-secondary">主估值仍可用；重试只请求估值分位副证据。</p>
      </CardBody>
    </Card>

    <Card>
      <SectionHeader title="基本面证据 · 缓存可能滞后" />
      <CardBody className="flex flex-col gap-sp-3">
        <SecondaryEvidenceState
          label="财务趋势"
          emptyMessage="暂无财务趋势数据"
          isPending={false}
          isError
          hasUsableData
          onRetry={() => undefined}
        />
        <div className="grid grid-cols-2 gap-sp-4">
          <StatCell label="ROE" value={<Num value={32.1} kind="pct" pctMode="percent" className="text-base" />} sub={<span className="text-bull-text">同比 +12.63%</span>} />
          <StatCell label="净利率" value={<Num value={52.3} kind="pct" pctMode="percent" className="text-base" />} sub={<span className="text-meta">显示上次趋势</span>} />
        </div>
      </CardBody>
    </Card>
  </div>
);
