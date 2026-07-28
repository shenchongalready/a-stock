import { fireEvent, render, screen, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import {
  useResearchTasks,
  useStartEventReport,
  useStartPremarketBrief,
  useStartResearchTask,
} from "@/api/hooks/research";
import { LabRuns } from "./LabRuns";

vi.mock("@/api/hooks/research", () => ({
  useResearchTasks: vi.fn(),
  useStartResearchTask: vi.fn(),
  useStartPremarketBrief: vi.fn(),
  useStartEventReport: vi.fn(),
}));

const stockStart = vi.fn();
const premarketStart = vi.fn();
const eventStart = vi.fn();
const flow = (mutate: ReturnType<typeof vi.fn>) => ({ mutate, isPending: false, taskId: null, conflict: null });

describe("LabRuns · 写动作确认与异步发起", () => {
  beforeEach(() => {
    stockStart.mockReset();
    premarketStart.mockReset();
    eventStart.mockReset();
    vi.mocked(useResearchTasks).mockReturnValue({ data: [], isPending: false, isError: false, error: null, isFetching: false, refetch: vi.fn() } as never);
    vi.mocked(useStartResearchTask).mockReturnValue(flow(stockStart) as never);
    vi.mocked(useStartPremarketBrief).mockReturnValue(flow(premarketStart) as never);
    vi.mocked(useStartEventReport).mockReturnValue(flow(eventStart) as never);
  });

  it("个股/盘前/事件均在确认前零 dispatch，确认后各发一次", () => {
    render(<LabRuns />);

    fireEvent.change(screen.getByPlaceholderText("600519.SH"), { target: { value: "300750.sz" } });
    const stockCard = screen.getByText("个股研判").closest("section")!;
    fireEvent.click(within(stockCard).getByRole("button", { name: "发起" }));
    expect(stockStart).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: "确认发起" }));
    expect(stockStart).toHaveBeenCalledWith({ task_type: "stock_analysis", ts_code: "300750.SZ" });

    const premarketCard = screen.getByText("盘前简报").closest("section")!;
    fireEvent.click(within(premarketCard).getByRole("button", { name: "发起" }));
    expect(premarketStart).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: "确认发起" }));
    expect(premarketStart).toHaveBeenCalledTimes(1);

    const eventCard = screen.getByText("事件研报").closest("section")!;
    fireEvent.click(within(eventCard).getByRole("button", { name: "发起" }));
    expect(eventStart).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: "确认发起" }));
    expect(eventStart).toHaveBeenCalledTimes(1);
  });
});
