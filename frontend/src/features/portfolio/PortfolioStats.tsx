import { Card, CardBody } from "@/components/data/Card";
import { StatCell } from "@/components/data/StatCell";
import { Num } from "@/components/ui/Num";
import { SourceBadge } from "@/components/data/SourceBadge";
import { useAccountOverview } from "@/api/hooks/accounts";
import { usePositions } from "@/api/hooks/portfolio";

/** 暗色 stat 条 `pfStats` 5 格(PAGESPEC §4 `.dc 1093`)。 */
export function PortfolioStats({ accountId }: { accountId?: string }) {
  const q = useAccountOverview(accountId ? { account_id: accountId } : undefined);
  const positions = usePositions(accountId ? { account_id: accountId } : undefined);
  const o = q.data ?? {};

  // FE-CONSUME-001 e:集中度**直接用真值** overview.top1_weight/hhi(BE-013 集中度下沉·个股聚合口径·已合)→ 真值优先;真值空(旧后端/无下沉)才 positions 本地算兜底。
  const mvs = (positions.data ?? []).map((p) => p.market_value ?? 0).filter((v) => v > 0);
  const totalMv = mvs.reduce((s, v) => s + v, 0);
  const localTop1 = totalMv > 0 ? (Math.max(...mvs) / totalMv) * 100 : null; // percent
  const localHhi = totalMv > 0 ? mvs.reduce((s, v) => s + (v / totalMv) ** 2, 0) : null;
  const top1Value = o.top1_weight ?? localTop1;
  const top1IsRatio = o.top1_weight != null && o.top1_weight <= 1; // 真值 ratio(0.0x·量纲核);本地算为 percent
  const hhi = o.hhi ?? localHhi;

  return (
    <Card tone="dark" elev={2} className="shadow-elev-focus">
      {/* 390 单列纵排(签名复评①副作用防护):全值 × text-2xl 两列会挤压重叠;字号线不缩,列数让。 */}
      <CardBody className="grid grid-cols-1 gap-sp-4 sm:grid-cols-3 lg:grid-cols-5">
        {/* 签名复评①(§2.5):hero 资产/市值/现金/盈亏=货币精确类 → kind="price" 全值 tabular(「1.01万」病灶主场)。 */}
        <StatCell onDark label="总资产" value={<Num value={o.total_assets ?? null} kind="price" className="text-on-dark" />} />
        <StatCell onDark label="持仓市值" value={<Num value={o.market_value ?? null} kind="price" className="text-on-dark" />} />
        <StatCell onDark label="可用现金" value={<Num value={o.cash_balance ?? null} kind="price" className="text-on-dark" />} />
        <StatCell
          onDark
          label="浮动盈亏"
          value={<Num value={o.floating_pnl ?? null} kind="price" tone="auto" sig />}
          sub={
            <span className="flex flex-col gap-px">
              {o.floating_pnl_ratio != null ? <Num value={o.floating_pnl_ratio} kind="pct" pctMode="ratio" tone="auto" sig /> : null}
              {/* FE-CONSUME-001 d:今日盈亏 today_pnl(BE-013 ③·金额)+ coverage<100% 标。 */}
              {o.today_pnl != null ? (
                <span className="text-[11px] text-on-dark-3">
                  今日 <Num value={o.today_pnl} kind="price" tone="auto" sig className="text-[11px]" />
                  {/* 批1-fix:coverage 对象 {covered,total} → 「覆盖 covered/total」(部分行情缺才显)。 */}
                  {o.today_pnl_coverage?.covered != null && o.today_pnl_coverage.total != null && o.today_pnl_coverage.covered < o.today_pnl_coverage.total ? <span className="text-on-dark-3"> · 覆盖 <Num value={o.today_pnl_coverage.covered} kind="int" className="text-[11px]" />/<Num value={o.today_pnl_coverage.total} kind="int" className="text-[11px]" /></span> : null}
                </span>
              ) : null}
            </span>
          }
        />
        {/* 批4:overview 无 today_pnl → 当日变动改集中度(首位权重 + HHI 副行);top1_weight/hhi 真环境空 → positions 本地算兜底。 */}
        <StatCell
          onDark
          label="集中度 · 首位"
          value={<Num value={top1Value ?? null} kind="pct" pctMode={top1IsRatio ? "ratio" : "percent"} signed={false} className="text-on-dark" />}
          sub={hhi != null ? <span className="text-on-dark-2">HHI <Num value={hhi} kind="plain" digits={3} className="text-on-dark-2" /></span> : <span className="text-on-dark-3">{o.position_count ?? (mvs.length || "—")} 只持仓</span>}
        />
      </CardBody>
      <CardBody className="pt-0">
        <SourceBadge label="账户概览" endpoint="/investment-accounts/overview" className="text-on-dark-3" />
      </CardBody>
    </Card>
  );
}
