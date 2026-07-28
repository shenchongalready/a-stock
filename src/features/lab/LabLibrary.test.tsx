import { render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { LabLibrary, LAB_REPORT_DETAIL_HEIGHT_PX, LAB_REPORT_LIST_HEIGHT_PX } from "./LabLibrary";

vi.mock("@/api/hooks/reports", () => ({
  useReportsWithFirstDetail: () => ({ data: undefined, isPending: true, isError: false }),
  useReportDetail: () => ({ data: undefined, isPending: true, isError: false }),
}));

vi.mock("@/api/hooks/watchlist", () => ({ useStageByCode: () => new Map() }));

describe("FE-F4-UPLOAD-LIMITS · Lab 移动详情 CLS", () => {
  it("研判详情 loading/内容共用 560px 移动端定高内滚，桌面只保底", () => {
    render(<LabLibrary />);

    const frame = screen.getByTestId("lab-report-detail-frame");
    const listFrame = screen.getByTestId("lab-report-list-frame");
    expect(LAB_REPORT_DETAIL_HEIGHT_PX).toBe(560);
    expect(LAB_REPORT_LIST_HEIGHT_PX).toBe(320);
    expect(frame).toHaveClass("h-[560px]", "overflow-y-auto", "lg:h-auto", "lg:min-h-[560px]", "lg:overflow-visible");
    expect(listFrame).toHaveClass("h-[320px]", "overflow-y-auto", "lg:h-auto", "lg:overflow-visible");
  });
});
