import { useEffect, useState } from "react";
import { useLocation, useSearchParams } from "react-router-dom";
import { toast } from "sonner";
import { useAlertRules } from "@/api/hooks/decision";
import type { AlertRule } from "@/api/schemas/decision";
import { isAlertTriggered, isWired } from "@/lib/semantics";
import { ALERT_RULE_PAGE_SIZE, alertRulePageCount, alertRulePageParams, readAlertRulePage } from "./decisionAlertPage";
import { DecisionAlertsView } from "./DecisionAlertsView";

// FE-F3 P1-05:触发看 status(=TRIGGERED,精确枚举);evaluation_status 仅能力接入态
// (WIRED/MODELED_NOT_WIRED,读 alert_rule/helpers.py 定),原局部反向 substring 误判已废。

/** decAlerts(PAGESPEC §3 `.dc 534`):埋伏/预警规则表(字段对 FE-HANDOFF-032;WIRED 看 evaluation_status)。 */
export function DecisionAlerts() {
  const location = useLocation();
  const [searchParams, setSearchParams] = useSearchParams();
  const rawPage = searchParams.get("alert_page");
  const page = readAlertRulePage(searchParams);
  const q = useAlertRules(alertRulePageParams(page));
  const [editing, setEditing] = useState<AlertRule | undefined>();
  const [formOpen, setFormOpen] = useState(false);
  const [deleting, setDeleting] = useState<AlertRule | undefined>();
  const rules = q.data?.rows ?? [];
  const total = q.data?.total ?? null;
  const pageCount = total == null ? null : alertRulePageCount(total);
  const wiredN = rules.filter((r) => isWired(r.evaluation_status)).length;
  const triggeredN = rules.filter((r) => isAlertTriggered(r.status)).length;

  const updatePage = (nextPage: number) => {
    const next = new URLSearchParams(searchParams);
    if (nextPage > 1) next.set("alert_page", String(nextPage));
    else next.delete("alert_page");
    setSearchParams(next);
  };

  useEffect(() => {
    const invalidPage = rawPage != null && page === 1 && rawPage !== "1";
    const overflowPage = pageCount != null && page > pageCount;
    if (!invalidPage && !overflowPage) return;
    const next = new URLSearchParams(searchParams);
    if (invalidPage || pageCount === 1) next.delete("alert_page");
    else if (overflowPage && pageCount != null) next.set("alert_page", String(pageCount));
    setSearchParams(next, { replace: true });
  }, [page, pageCount, rawPage, searchParams, setSearchParams]);

  const copyUrl = async () => {
    try {
      const url = new URL(`${location.pathname}${location.search}${location.hash}`, window.location.origin).toString();
      await navigator.clipboard.writeText(url);
      toast.success("已复制预警分页链接");
    } catch {
      toast.error("复制链接失败");
    }
  };

  const first = total != null && total > 0 ? (page - 1) * ALERT_RULE_PAGE_SIZE + 1 : 0;
  const last = q.data ? (page - 1) * ALERT_RULE_PAGE_SIZE + q.data.rows.length : 0;
  return <DecisionAlertsView
    query={q} page={page} pageCount={pageCount} total={total} first={first} last={last}
    wired={wiredN} triggered={triggeredN} editing={editing} deleting={deleting} formOpen={formOpen}
    onNew={() => { setEditing(undefined); setFormOpen(true); }}
    onEdit={(rule) => { setEditing(rule); setFormOpen(true); }} onDelete={setDeleting}
    onFormOpenChange={setFormOpen} onDeleteOpenChange={(open) => { if (!open) setDeleting(undefined); }}
    onPage={updatePage} onCopyUrl={() => void copyUrl()}
  />;
}
