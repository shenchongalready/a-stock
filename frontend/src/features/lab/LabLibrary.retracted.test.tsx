import { render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { reportRetractedFixture, reportRowFixture } from "@/api/msw/fixtures";
import { LabLibrary } from "./LabLibrary";

vi.mock("@/api/hooks/reports", () => ({
  useReportsWithFirstDetail: () => ({ data: [reportRowFixture], isPending: false, isError: false }),
  useReportDetail: () => ({ data: reportRetractedFixture, isPending: false, isError: false }),
}));
vi.mock("@/api/hooks/watchlist", () => ({ useStageByCode: () => new Map() }));

describe("FE-AUDIT-008B · Lab 报告撤回竞态", () => {
  it("列表选中后详情 tombstone 落撤回态，不降成读取错误", () => {
    render(<LabLibrary />);
    expect(screen.getByText("报告已撤回")).toBeInTheDocument();
    expect(screen.queryByText("报告读取失败")).not.toBeInTheDocument();
  });
});
