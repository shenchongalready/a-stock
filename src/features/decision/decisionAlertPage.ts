export const ALERT_RULE_PAGE_SIZE = 50;

/** URL `alert_page` 只接受正整数；非法值诚实归一到第一页。 */
export function readAlertRulePage(searchParams: URLSearchParams): number {
  const raw = searchParams.get("alert_page");
  const parsed = Number(raw);
  return raw != null && Number.isInteger(parsed) && parsed > 0 ? parsed : 1;
}

/** Summary 与规则表必须复用同形参数，确保 React Query 只发一条首屏 GET。 */
export function alertRulePageParams(page: number) {
  return { limit: ALERT_RULE_PAGE_SIZE, offset: (page - 1) * ALERT_RULE_PAGE_SIZE };
}

export function alertRulePageCount(total: number): number {
  return Math.max(1, Math.ceil(total / ALERT_RULE_PAGE_SIZE));
}
