import { render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { backtestRunFixture } from "@/api/msw/lab-fixtures";
import { quantBacktestRunLookupSchema } from "@/api/schemas/quant";
import { LabBacktestResult } from "./LabBacktestResult";

vi.mock("@/components/charts/SuperChartLazy", () => ({
  SuperChart: () => <div data-testid="backtest-chart" />,
}));

const windows = [
  { idx: 1, window: 1, return: 0.08, sharpe: 1.2 },
  { idx: 2, window: 2, return: 0.04, sharpe: -0.2 },
  { idx: 3, window: 3, return: -0.01, sharpe: 0.7 },
  { idx: 4, window: 4, return: 0.03, sharpe: -0.1 },
  { idx: 5, window: 5, return: 0.02, sharpe: -0.3 },
];

describe("Walk-Forward 一致性真口径", () => {
  it("真实数字 window 1..5 解析通过，且拒绝字符串/布尔/小数/非正数", () => {
    const valid = {
      ...backtestRunFixture,
      run: { ...backtestRunFixture.run, walk_forward: { windows } },
    };
    expect(quantBacktestRunLookupSchema.safeParse(valid).success).toBe(true);
    for (const window of ["1", false, true, 1.5, 0, -1]) {
      const invalid = {
        ...valid,
        run: { ...valid.run, walk_forward: { windows: [{ ...windows[0], window }] } },
      };
      expect(quantBacktestRunLookupSchema.safeParse(invalid).success, `window=${String(window)}`).toBe(false);
    }
  });

  it("只渲后端正收益窗口占比，不采用旧 pass_ratio 或 Sharpe 正值占比", () => {
    const payload: unknown = {
      ...backtestRunFixture,
      run: {
        ...backtestRunFixture.run,
        walk_forward: { windows, consistency_rate: 0.8, pass_ratio: 0.4 },
      },
    };
    const run = quantBacktestRunLookupSchema.parse(payload);
    expect(run.walk_forward).not.toHaveProperty("pass_ratio");

    render(<LabBacktestResult run={run} />);
    expect(screen.getByText("0.8")).toBeInTheDocument();
    expect(screen.getByText(/5 段中 4 段收益为正 · 一致性 0.8/)).toBeInTheDocument();
    expect(screen.getByText(/5 段滚动窗口,4 段收益为正；一致性 = 正收益窗口占比/)).toBeInTheDocument();
    expect(screen.queryByText("0.4")).not.toBeInTheDocument();
  });

  it("真键缺失时显待计算，不按窗口 Sharpe 自算冒充", () => {
    const payload: unknown = {
      ...backtestRunFixture,
      run: { ...backtestRunFixture.run, walk_forward: { windows } },
    };
    const run = quantBacktestRunLookupSchema.parse(payload);

    render(<LabBacktestResult run={run} />);
    expect(screen.getByText("待计算")).toBeInTheDocument();
    expect(screen.queryByText("0.4")).not.toBeInTheDocument();
    expect(screen.getByText(/一致性 = 正收益窗口占比/)).toBeInTheDocument();
  });
});
