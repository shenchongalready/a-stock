import { Meter } from "./Meter";

const Row = ({ label, children }: { label: string; children: React.ReactNode }) => (
  <div className="flex items-center gap-sp-3">
    <span className="w-32 shrink-0 text-xs text-meta">{label}</span>
    <div className="flex-1">{children}</div>
  </div>
);

/** P0-1 三形态全态展板:填充(四 tone)/发散(正/负/零)/多段/空轨/动态色。 */
export const MeterStates = () => (
  <div className="flex w-[520px] flex-col gap-sp-3 bg-page p-sp-4">
    <Row label="fill · bull 72%"><Meter value={72} tone="bull" /></Row>
    <Row label="fill · bear 35%"><Meter value={35} tone="bear" /></Row>
    <Row label="fill · brand 58%"><Meter value={58} tone="brand" /></Row>
    <Row label="fill · info 细轨"><Meter value={64} tone="info" className="h-1.5" /></Row>
    <Row label="fill · 空(null 不伪造)"><Meter value={null} /></Row>
    <Row label="fill · 动态色(评级)"><Meter value={82} fillStyle={{ background: "var(--warn)" }} className="h-1.5 rounded-full" /></Row>
    <Row label="diverging · +32"><Meter kind="diverging" value={32} className="h-3" /></Row>
    <Row label="diverging · -18"><Meter kind="diverging" value={-18} className="h-3" /></Row>
    <Row label="diverging · 0 仅基准线"><Meter kind="diverging" value={0} className="h-3" /></Row>
    <Row label="diverging · 粗轨 h-4"><Meter kind="diverging" value={44} className="h-4" /></Row>
    <Row label="segments · 涨/平/跌">
      <Meter kind="segments" segments={[{ value: 46, tone: "bull" }, { value: 18, tone: "neutral" }, { value: 36, tone: "bear" }]} aria-label="涨跌平分布" />
    </Row>
  </div>
);
