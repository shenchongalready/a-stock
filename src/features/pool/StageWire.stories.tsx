import { Card, CardBody } from "@/components/data/Card";
import { Badge } from "@/components/ui/Badge";
import { Num } from "@/components/ui/Num";
import { LifecycleBadge } from "@/components/data/LifecycleBadge";

/**
 * FE-4 三页接入(K-2 只读):徽标嵌入真实上下文的视觉密度演示——
 * 个股头部行(名称/代码/行业旁)与 持仓/档案表行(名称旁 inline)。不在池 = 不渲(诚实,第三行示例)。
 */
export const InContexts = () => (
  <div className="flex w-[560px] flex-col gap-sp-3">
    {/* 个股头部行上下文 */}
    <Card>
      <CardBody className="flex items-center gap-sp-2">
        <h1 className="text-xl font-semibold text-primary">贵州茅台</h1>
        <Num value="600519.SH" kind="code" className="text-sm text-meta" />
        <Badge tone="neutral">白酒</Badge>
        <LifecycleBadge stage="VERIFYING" />
      </CardBody>
    </Card>
    {/* 持仓/档案表行上下文(名称旁 inline;第三行不在池 → 无徽标) */}
    <Card>
      <CardBody className="py-sp-1">
        <ul className="divide-y divide-hairline text-sm">
          {[
            { name: "宁德时代", code: "300750.SZ", stage: "HOLDING" },
            { name: "美的集团", code: "000333.SZ", stage: "DECIDED" },
            { name: "招商银行", code: "600036.SH", stage: undefined },
          ].map((r) => (
            <li key={r.code} className="flex items-center gap-sp-2 py-sp-2">
              <span className="flex items-center gap-sp-1 text-primary">
                {r.name}
                <LifecycleBadge stage={r.stage} />
              </span>
              <Num value={r.code} kind="code" className="ml-auto text-[11px] text-meta" />
            </li>
          ))}
        </ul>
      </CardBody>
    </Card>
  </div>
);
