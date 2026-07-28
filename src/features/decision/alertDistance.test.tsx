import type { ReactNode } from "react";
import { render, screen } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { describe, expect, it, vi } from "vitest";
import { alertRuleSchema, type AlertRule, type AlertRulePage } from "@/api/schemas/decision";
import { DecisionAlertsView } from "./DecisionAlertsView";
import { AlertDistance, getAlertDistanceModel } from "./alertDistance";

vi.mock("@/components/data/DataTable", () => ({
  DataTable: ({ columns, rows, className }: { columns: Array<{ key: string; header: ReactNode; render: (row: AlertRule) => ReactNode }>; rows: AlertRule[]; className?: string }) => (
    <div data-testid="distance-table" className={className}>
      {columns.map((column) => <span key={column.key}>{column.header}</span>)}
      {rows.map((row) => <div key={String(row.id)}>{columns.map((column) => <span key={column.key}>{column.render(row)}</span>)}</div>)}
    </div>
  ),
}));

const unitByType = [
  ["PRICE_REACH_BUY", "relative_ratio"], ["PRICE_REACH_SELL", "relative_ratio"],
  ["STOP_LOSS", "relative_ratio"], ["TAKE_PROFIT", "relative_ratio"],
  ["DROP_BELOW_COST_PCT", "ratio_delta"], ["VALUATION_LOW_PCTL", "percentile_delta"],
  ["MAJOR_NEGATIVE_EVENT", "score_delta"], ["FUTURE_RULE", null],
] as const;

function rule(overrides: Partial<AlertRule> = {}): AlertRule {
  return alertRuleSchema.parse({
    id: 1, ts_code: "600519.SH", rule_type: "PRICE_REACH_BUY", comparator: "LTE",
    threshold_value: 10, last_distance: 0.125, last_distance_unit: "relative_ratio",
    last_distance_pct: -0.99, ...overrides,
  });
}

describe("K-32 告警距离量纲", () => {
  it.each(unitByType)("%s 接受契约单位 %s", (ruleType, unit) => {
    expect(alertRuleSchema.safeParse({ ...rule(), rule_type: ruleType, last_distance_unit: unit }).success).toBe(true);
  });

  it.each(["relative_ratio", "ratio_delta", "percentile_delta", "score_delta"] as const)("%s 保留正负零与 null", (unit) => {
    for (const value of [0.125, -0.125, 0, null]) expect(getAlertDistanceModel(value, unit).value).toBe(value);
  });

  it.each([undefined, "percent", 1, true])("坏 unit=%s fail closed", (unit) => {
    expect(alertRuleSchema.safeParse({ ...rule(), last_distance_unit: unit }).success).toBe(false);
  });

  it.each([undefined, "0.1", true, Number.NaN, Number.POSITIVE_INFINITY])("坏 distance=%s fail closed", (value) => {
    expect(alertRuleSchema.safeParse({ ...rule(), last_distance: value }).success).toBe(false);
  });

  it("组件只读新字段；legacy 故意矛盾也不覆盖，unknown 不猜单位", () => {
    const { rerender } = render(<AlertDistance rule={rule()} />);
    expect(screen.getByText("+12.50%")).toBeInTheDocument();
    expect(document.body.textContent).not.toContain("-99.00%");
    rerender(<AlertDistance rule={rule({ rule_type: "FUTURE_RULE", last_distance: 9, last_distance_unit: null })} />);
    expect(document.body.textContent).toContain("— / 单位未知");
    expect(document.body.textContent).not.toContain("9");
  });

  it("真实告警视图按四量纲渲染，390px 保持横向表提示与稳定最小宽度", () => {
    const rows = [
      rule({ id: 1, last_distance: 0.125, last_distance_unit: "relative_ratio" }),
      rule({ id: 2, last_distance: -0.015, last_distance_unit: "ratio_delta" }),
      rule({ id: 3, last_distance: 3, last_distance_unit: "percentile_delta" }),
      rule({ id: 4, last_distance: 0, last_distance_unit: "score_delta" }),
      rule({ id: 5, rule_type: "FUTURE_RULE", last_distance: null, last_distance_unit: null }),
    ];
    const data: AlertRulePage = { rows, total: rows.length, limit: 50, offset: 0, price_basis: "INTRADAY_1M" };
    const query = { data, isPending: false, isError: false, isFetching: false, error: null, refetch: vi.fn() } as never;
    const client = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } });
    render(<QueryClientProvider client={client}><DecisionAlertsView
      query={query} page={1} pageCount={1} total={5} first={1} last={5} wired={0} triggered={0}
      formOpen={false} onNew={vi.fn()} onEdit={vi.fn()} onDelete={vi.fn()} onFormOpenChange={vi.fn()}
      onDeleteOpenChange={vi.fn()} onPage={vi.fn()} onCopyUrl={vi.fn()}
    /></QueryClientProvider>);
    expect(screen.getByText("规则距离")).toBeInTheDocument();
    expect(document.body.textContent).toContain("-1.50 个百分点");
    expect(document.body.textContent).toContain("3.00 分位点");
    expect(document.body.textContent).toContain("0.00 分");
    expect(screen.getByText("横向滑动查看完整规则")).toBeInTheDocument();
    expect(screen.getByTestId("distance-table")).toHaveClass("min-w-[920px]");
  });
});
