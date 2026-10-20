import { Card, SectionHeader, CardBody } from "@/components/data/Card";
import { DataBlock, EmptyState } from "@/components/ui/DataBlock";
import { Num } from "@/components/ui/Num";
import { Badge } from "@/components/ui/Badge";
import { SourceBadge } from "@/components/data/SourceBadge";
import { RiskGauge } from "@/components/data/RiskGauge";
import { useRiskSnapshot } from "@/api/hooks/portfolio";
import type { RiskSnapshot } from "@/api/schemas/portfolio";
import { Meter } from "@/components/ui/Meter";
// §2.3 判断维度色红线:风险等级走状态语义(高=warn/低=info/中=中性),收编 lib/riskTone。
import { riskBadgeTone } from "@/lib/riskTone";

/**
 * pfRisk(FE-F2-PORTFOLIO-TRUTH ①真形):左 风险等级 + 研判置信度 + 风险驱动 | 右 组合因子暴露。
 * ★仪表裁定(读码实锤):后端无独立数值风险分——risk_level=三档字符串、confidence_score=
 * 风险评估的数据置信(0-100·缺因子/低覆盖扣分)→ 仪表诚实标「研判置信度」,禁冒充风险分。
 */
export function PortfolioRisk({ accountId }: { accountId?: string }) {
  const q = useRiskSnapshot(accountId ? { account_id: accountId } : undefined);
  return (
    <DataBlock
      query={q}
      isEmpty={(d: RiskSnapshot) => (d.summary?.risk_drivers ?? []).length === 0 && (d.risk_exposure?.factor_exposure ?? []).length === 0 && d.summary?.confidence_score == null && d.summary?.risk_level == null}
      empty={<EmptyState title="暂无风险态势" />}
      errorMessage="风险态势读取失败"
    >
      {(d) => {
        const confidence = d.summary?.confidence_score;
        const level = d.summary?.risk_level;
        const drivers = d.summary?.risk_drivers ?? [];
        const exposures = d.risk_exposure?.factor_exposure ?? [];
        return (
        <div className="grid grid-cols-1 gap-sp-3 lg:grid-cols-2">
          <Card>
            <SectionHeader title="风险态势" meta={<SourceBadge label="风险快照" endpoint="/analytics/portfolio/risk-snapshot" />} />
            <CardBody className="flex flex-col gap-sp-3">
              {/* 等级=主判定(三档徽标);仪表=研判置信度(数据覆盖·非风险分,诚实标注)。 */}
              <div className="flex items-center gap-sp-4">
                <div className="flex flex-col items-center gap-sp-1">
                  <RiskGauge score={confidence} />
                  <span className="text-[11px] text-meta">研判置信度</span>
                </div>
                <div className="flex flex-col gap-sp-1">
                  {level ? <Badge tone={riskBadgeTone(level)}>风险等级 {level}</Badge> : null}
                  {d.summary?.suggested_cash_ratio != null ? (
                    <span className="text-xs text-meta">建议现金 <Num value={d.summary.suggested_cash_ratio} kind="pct" pctMode={d.summary.suggested_cash_ratio <= 1 ? "ratio" : "percent"} /></span>
                  ) : null}
                  {d.summary?.target_equity_exposure != null ? (
                    <span className="text-xs text-meta">目标权益 <Num value={d.summary.target_equity_exposure} kind="pct" pctMode={d.summary.target_equity_exposure <= 1 ? "ratio" : "percent"} /></span>
                  ) : null}
                  <span className="text-[10.5px] text-meta">置信度=风险评估的数据覆盖(缺因子扣分),非风险分。</span>
                </div>
              </div>
              {/* 风险驱动(summary.risk_drivers 真键:HIGH/MEDIUM 解释 + 因子预算破限 + 最差压力)。 */}
              <ul className="flex flex-col gap-sp-2">
                {drivers.map((it, i) => (
                  <li key={`${it.type ?? ""}-${i}`} className="flex items-start gap-sp-2 text-sm">
                    <span className="shrink-0 text-secondary">{it.label ?? "—"}</span>
                    {it.level ? <Badge tone={riskBadgeTone(it.level)}>{it.level}</Badge> : null}
                    {it.message ? <span className="min-w-0 flex-1 text-xs leading-relaxed text-meta">{it.message}</span> : null}
                  </li>
                ))}
                {drivers.length === 0 ? <li className="text-xs text-meta">无 HIGH/MEDIUM 风险驱动。</li> : null}
              </ul>
            </CardBody>
          </Card>

          <Card>
            <SectionHeader title="组合因子暴露" meta={<span className="text-xs text-meta">加权因子分(0-100)· 覆盖=有该因子数据的持仓权重</span>} />
            <CardBody>
              {exposures.length > 0 ? (
                <ul className="flex flex-col gap-sp-2">
                  {exposures.map((f, i) => (
                    <li key={f.factor ?? i} className="flex items-center gap-sp-3 text-xs">
                      <span className="w-20 shrink-0 truncate text-secondary">{f.label ?? f.factor ?? "—"}</span>
                      <Meter value={f.weighted_score ?? null} tone="brand" className="h-1.5 flex-1" aria-label="加权因子分" />
                      <Num value={f.weighted_score ?? null} kind="plain" digits={1} className="w-12 text-right" />
                      <span className="w-16 text-right text-meta">
                        覆盖 <Num value={f.coverage_weight ?? null} kind="pct" pctMode="ratio" signed={false} digits={0} className="text-[11px]" />
                      </span>
                    </li>
                  ))}
                </ul>
              ) : (
                <p className="text-xs text-meta">暂无因子暴露数据</p>
              )}
            </CardBody>
          </Card>
        </div>
        );
      }}
    </DataBlock>
  );
}
