import { Num } from "./Num";

const Row = ({ label, children }: { label: string; children: React.ReactNode }) => (
  <div className="flex items-center justify-between gap-sp-6 border-b border-hairline py-sp-2">
    <span className="text-xs text-meta">{label}</span>
    <span>{children}</span>
  </div>
);

export const Tones = () => (
  <div className="w-80 rounded-card border border-line bg-card p-sp-4">
    <Row label="涨(auto→红·小字 AA)">
      <Num value={2.45} kind="pct" pctMode="percent" tone="auto" />
    </Row>
    <Row label="跌(auto→绿·小字 AA)">
      <Num value={-1.32} kind="pct" pctMode="percent" tone="auto" />
    </Row>
    <Row label="平(中性)">
      <Num value={0} kind="pct" pctMode="percent" tone="auto" />
    </Row>
    <Row label="涨(sig 大字签名色)">
      <Num value={2.45} kind="pct" pctMode="percent" tone="auto" sig className="text-2xl font-semibold" />
    </Row>
    <Row label="跌(sig 大字签名色)">
      <Num value={-1.32} kind="pct" pctMode="percent" tone="auto" sig className="text-2xl font-semibold" />
    </Row>
    <Row label="价格">
      <Num value={1234.5} kind="price" />
    </Row>
    <Row label="大额(亿)">
      <Num value={123456789} kind="large" />
    </Row>
    <Row label="代码">
      <Num value="600519.SH" kind="code" />
    </Row>
  </div>
);

export const EdgeCases = () => (
  <div className="w-80 rounded-card border border-line bg-card p-sp-4">
    <Row label="null → 破折号">
      <Num value={null} kind="price" />
    </Row>
    <Row label="超长不截断">
      <Num value={9876543210.12} kind="price" />
    </Row>
    <Row label="ratio 模式">
      <Num value={0.0825} kind="pct" pctMode="ratio" tone="auto" />
    </Row>
  </div>
);
