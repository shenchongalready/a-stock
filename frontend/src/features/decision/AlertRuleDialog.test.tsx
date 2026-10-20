import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { useCreateAlertRule, useDeleteAlertRule, useUpdateAlertRule } from "@/api/hooks/decision";
import { AlertRuleDialog, DeleteAlertRuleDialog } from "./AlertRuleDialog";

vi.mock("@/api/hooks/decision", () => ({
  useCreateAlertRule: vi.fn(),
  useUpdateAlertRule: vi.fn(),
  useDeleteAlertRule: vi.fn(),
}));

const createMutateAsync = vi.fn();
const updateMutateAsync = vi.fn();
const deleteMutate = vi.fn();

describe("AlertRuleDialog · 预警 CRUD 写确认", () => {
  beforeEach(() => {
    createMutateAsync.mockReset().mockResolvedValue({ id: 8 });
    updateMutateAsync.mockReset().mockResolvedValue({ id: 7 });
    deleteMutate.mockReset();
    vi.mocked(useCreateAlertRule).mockReturnValue({ isPending: false, mutateAsync: createMutateAsync } as never);
    vi.mocked(useUpdateAlertRule).mockReturnValue({ isPending: false, mutateAsync: updateMutateAsync } as never);
    vi.mocked(useDeleteAlertRule).mockReturnValue({ isPending: false, mutate: deleteMutate } as never);
  });

  it("规则与四态展示中文，但 option value 保持 canonical 英文", () => {
    render(<AlertRuleDialog open onOpenChange={vi.fn()} />);
    const ruleType = screen.getByLabelText("规则类型");
    const status = screen.getByLabelText("状态");
    expect(within(ruleType).getByRole("option", { name: "到达买入价" })).toHaveValue("PRICE_REACH_BUY");
    expect(within(ruleType).getByRole("option", { name: "重大负面事件" })).toHaveValue("MAJOR_NEGATIVE_EVENT");
    for (const [value, label] of [
      ["ACTIVE", "监控中"],
      ["PAUSED", "已暂停"],
      ["TRIGGERED", "已触发"],
      ["EXPIRED", "已过期"],
    ]) {
      expect(within(status).getByRole("option", { name: label })).toHaveValue(value);
    }
  });

  it("新建表单只在确认后 POST 真 rule_type/comparator/threshold 形", async () => {
    render(<AlertRuleDialog open onOpenChange={vi.fn()} />);
    fireEvent.change(screen.getByLabelText("股票代码"), { target: { value: "600519.SH" } });
    fireEvent.change(screen.getByLabelText("股票名称(可空)"), { target: { value: "贵州茅台" } });
    fireEvent.change(screen.getByLabelText("规则类型"), { target: { value: "TAKE_PROFIT" } });
    fireEvent.change(screen.getByLabelText("比较符"), { target: { value: "GTE" } });
    fireEvent.change(screen.getByLabelText("阈值(事件型可空)"), { target: { value: "1800" } });
    expect(createMutateAsync).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: "确认创建" }));
    await waitFor(() => expect(createMutateAsync).toHaveBeenCalledWith(
      expect.objectContaining({ ts_code: "600519.SH", stock_name: "贵州茅台", rule_type: "TAKE_PROFIT", comparator: "GTE", threshold_value: 1800 }),
      expect.stringMatching(/^alert-create:\d+$/),
    ));
  });

  it("编辑只 PATCH 后端允许字段，删除须独立二次确认", async () => {
    const rule = { id: 7, ts_code: "300750.SZ", stock_name: "宁德时代", rule_type: "STOP_LOSS", comparator: "LTE", threshold_value: 180, cooldown_seconds: 3600, valid_until: null, status: "ACTIVE", last_distance: null, last_distance_unit: "relative_ratio" as const };
    const view = render(<AlertRuleDialog rule={rule} open onOpenChange={vi.fn()} />);
    fireEvent.change(screen.getByLabelText("阈值(事件型可空)"), { target: { value: "175" } });
    fireEvent.click(screen.getByRole("button", { name: "确认保存" }));
    await waitFor(() => expect(updateMutateAsync).toHaveBeenCalledWith(
      { id: 7, patch: expect.objectContaining({ threshold_value: 175, comparator: "LTE" }) },
    ));
    view.unmount();

    render(<DeleteAlertRuleDialog rule={rule} open onOpenChange={vi.fn()} />);
    expect(deleteMutate).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: "确认删除" }));
    expect(deleteMutate).toHaveBeenCalledWith(7, expect.any(Object));
  });
});
