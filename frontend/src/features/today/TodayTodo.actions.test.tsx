import { fireEvent, render, screen, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import type { ActionItem } from "@/api/schemas/decision";
import type { WorkbenchKey, WorkbenchSlot } from "./workbench";
import { WorkbenchView } from "./TodayTodo";

function item(id: number, name: string, status: string): ActionItem {
  return {
    id,
    ts_code: `00000${id}.SZ`,
    stock_name: name,
    source_type: "ALERT",
    action: "预警",
    priority: id,
    status,
    actionable: true,
  };
}

function slots(): Record<WorkbenchKey, WorkbenchSlot> {
  return {
    VERIFY: { count: 1, top: [item(1, "待处理股票", "PENDING")] },
    REPORT: { count: 1, top: [item(2, "已确认股票", "ACKED")] },
    ALERT: { count: 1, top: [item(3, "已完成股票", "DONE")] },
    REVIEW: { count: 1, top: [item(4, "已忽略股票", "DISMISSED")] },
  };
}

function rowFor(name: string) {
  const row = screen.getByText(name).closest("button")?.parentElement;
  if (!row) throw new Error(`missing row ${name}`);
  return row;
}

describe("TodayTodo Action Queue row matrix", () => {
  it("真实工作台组头不再显示英文 subtitle/status", () => {
    render(<WorkbenchView slots={slots()} onGo={vi.fn()} />);
    for (const label of ["候选池", "研判已完成", "事件命中与价格预警", "复盘到期"]) {
      expect(screen.getAllByText(label).length).toBeGreaterThan(0);
    }
    for (const raw of ["CANDIDATE", "REPORT_DONE", "EVENT_HIT", "REVIEW_DUE"]) {
      expect(screen.queryByText(raw)).toBeNull();
    }
  });

  it("PENDING/ACKED 可用动作正确，终态零写入口，pending 只禁当前 id", () => {
    render(
      <WorkbenchView
        slots={slots()}
        onGo={vi.fn()}
        onAck={vi.fn()}
        onResolve={vi.fn()}
        pendingIds={new Set(["1"])}
      />,
    );
    const pending = within(rowFor("待处理股票"));
    expect(pending.getByRole("button", { name: "确认" })).toBeDisabled();
    expect(pending.getByRole("button", { name: "完成" })).toBeDisabled();
    expect(pending.getByRole("button", { name: /待处理股票/ })).toBeEnabled();

    const acked = within(rowFor("已确认股票"));
    expect(acked.getByRole("button", { name: "已确认" })).toBeDisabled();
    expect(acked.getByRole("button", { name: "完成" })).toBeEnabled();
    expect(within(rowFor("已完成股票")).getAllByRole("button")).toHaveLength(1);
    expect(within(rowFor("已忽略股票")).getAllByRole("button")).toHaveLength(1);
  });

  it("行导航与各自写动作仍绑定当前 item", () => {
    const onGo = vi.fn();
    const onAck = vi.fn();
    const onResolve = vi.fn();
    render(<WorkbenchView slots={slots()} onGo={onGo} onAck={onAck} onResolve={onResolve} />);

    fireEvent.click(within(rowFor("待处理股票")).getByRole("button", { name: "确认" }));
    fireEvent.click(within(rowFor("已确认股票")).getByRole("button", { name: "完成" }));
    fireEvent.click(within(rowFor("已完成股票")).getByRole("button", { name: /已完成股票/ }));
    expect(onAck).toHaveBeenCalledWith(1);
    expect(onResolve).toHaveBeenCalledWith(2);
    expect(onGo).toHaveBeenCalledWith("/decision");
  });
});
