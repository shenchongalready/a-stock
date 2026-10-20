import { Card, CardBody } from "@/components/data/Card";
import { StatCell } from "@/components/data/StatCell";
import { Num } from "@/components/ui/Num";
import { useSearchParams } from "react-router-dom";
import { useTradePlans, useDecisionJournal, useAlertRules } from "@/api/hooks/decision";
import { labelOf, TRADE_PLAN_STATUS_LABELS } from "@/lib/enumLabels";
import { isAlertTriggered } from "@/lib/semantics";
import { alertRulePageParams, readAlertRulePage } from "./decisionAlertPage";

/** decSummary(PAGESPEC §3 `.dc 426`):关键摘要 4 格(复用各视图 query、RQ 去重缓存)。 */
export function DecisionSummary() {
  const [searchParams] = useSearchParams();
  const alertPage = readAlertRulePage(searchParams);
  const plans = useTradePlans({ limit: 50, offset: 0 });
  const journal = useDecisionJournal();
  const alerts = useAlertRules(alertRulePageParams(alertPage));

  const planCount = plans.data?.total ?? null;
  const j = journal.data;
  const journalCount = j?.summary?.total_plans ?? j?.summary?.count ?? j?.recent.length ?? null;
  const totalRealized = j?.summary?.total_realized_pnl ?? null;
  const avgRealized = j?.summary?.avg_realized_pnl ?? null;
  const filledN = j?.summary?.filled_plans ?? null;
  // FE-F3 P1-05:触发看 status=TRIGGERED(精确枚举);evaluation_status 是能力接入态,触发数不可拿它算。
  const alertTotal = alerts.data?.total ?? null;
  const triggered = alerts.data?.rows.filter((a) => isAlertTriggered(a.status)).length ?? null;

  return (
    <Card tone="dark" elev={2} className="shadow-elev-focus">
      <CardBody className="grid grid-cols-2 gap-sp-4 sm:grid-cols-4">
        <StatCell onDark label="决策卡" value={<Num value={planCount} kind="int" className="text-on-dark" />} />
        <StatCell onDark label="决策日志" value={<Num value={journalCount} kind="int" className="text-on-dark" />} />
        <StatCell
          onDark
          label="已实现盈亏总额"
          value={<Num value={totalRealized} kind="price" tone="auto" sig />}
          sub={<span className="text-xs text-on-dark-2">仅 {labelOf(TRADE_PLAN_STATUS_LABELS, "FILLED")}{filledN != null ? `(${filledN} 笔)` : ""} · 均值 <Num value={avgRealized} kind="price" tone="auto" className="text-xs" /></span>}
        />
        <StatCell
          onDark
          label="预警规则"
          value={<Num value={alertTotal} kind="int" className="text-on-dark" />}
          sub={<span className="text-xs text-on-dark-2">本页触发 <Num value={triggered} kind="int" className="text-xs text-on-dark-2" /> 条</span>}
        />
      </CardBody>
    </Card>
  );
}
