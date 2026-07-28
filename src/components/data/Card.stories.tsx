import { Card, SectionHeader, CardBody } from "./Card";
import { StatCell } from "./StatCell";
import { Num } from "@/components/ui/Num";
import { SourceBadge } from "./SourceBadge";
import { Button } from "@/components/ui/Button";
import { Dialog } from "@/components/ui/Dialog";

export const StandardCard = () => (
  <Card elev={1} className="w-[28rem]">
    <SectionHeader title="今日待办" meta={<SourceBadge label="ActionQueue" />} action={<Button size="sm">全部</Button>} />
    <CardBody>
      <p className="text-sm text-secondary">卡壳 + 区块头 + 内容区组合示例。</p>
    </CardBody>
  </Card>
);

export const DarkStatStrip = () => (
  <Card tone="dark" className="w-[36rem]">
    <CardBody className="grid grid-cols-3 gap-sp-4">
      <StatCell onDark label="总资产" value={<Num value={1284500} kind="large" className="text-on-dark" />} sub="较昨日" />
      <StatCell
        onDark
        label="今日盈亏"
        value={<Num value={4820} kind="large" tone="auto" sig />}
        sub={<Num value={1.42} kind="pct" pctMode="percent" tone="auto" sig />}
      />
      <StatCell onDark label="持仓集中度" value={<Num value={38.5} kind="pct" pctMode="percent" className="text-on-dark" />} sub="前三大" />
    </CardBody>
  </Card>
);

export const SunkenCard = () => (
  <Card tone="sunken" className="w-80">
    <CardBody>
      <span className="text-xs text-meta">下沉卡(表头/内嵌区)</span>
    </CardBody>
  </Card>
);

export const ElevationScale = () => (
  <div className="grid w-[52rem] grid-cols-3 gap-sp-4 bg-page p-sp-6">
    {([0, 1, 2] as const).map((elev) => (
      <Card key={elev} elev={elev}>
        <CardBody><span className="text-sm text-primary">Elevation {elev}</span></CardBody>
      </Card>
    ))}
    <Card elev={2} className="shadow-elev-focus">
      <CardBody><span className="text-sm font-semibold text-primary">唯一焦点</span></CardBody>
    </Card>
    <Card tone="sunken">
      <CardBody><span className="text-sm text-secondary">Sunken · 无投影</span></CardBody>
    </Card>
    <button type="button" className="rounded-card border border-line bg-card p-sp-4 text-left text-sm text-primary shadow-elev-1 transition-colors hover:bg-sunken active:bg-sunken">
      可点击表面
    </button>
  </div>
);

export const DialogElevation = () => (
  <Dialog open onOpenChange={() => {}} title="Elevation 对话框" description="共享 Dialog 使用 elev-2">
    <p className="text-sm text-secondary">内容层不新增独立焦点。</p>
  </Dialog>
);
