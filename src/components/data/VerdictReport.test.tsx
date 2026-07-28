import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { reportDetailSchema } from "@/api/schemas/reports";
import { reportDetailFixture, reportRetractedFixture } from "@/api/msw/fixtures";
import { VerdictReport } from "./VerdictReport";

describe("FE-AUDIT-008B · ReportDetail tombstone", () => {
  it("active 与 RETRACTED 200 都通过严格 schema，缺 content_markdown 仍失败", () => {
    expect(reportDetailSchema.safeParse(reportDetailFixture).success).toBe(true);
    expect(reportDetailSchema.safeParse(reportRetractedFixture).success).toBe(true);
    const { content_markdown: _content, ...malformed } = reportDetailFixture;
    expect(reportDetailSchema.safeParse(malformed).success).toBe(false);
    expect(reportDetailSchema.safeParse({ ...reportDetailFixture, citations: ["not-an-object"] }).success).toBe(false);
  });

  it("段级引用原位保留，报告级跨层去重且空对象不生成匿名引用", () => {
    const report = reportDetailSchema.parse({
      ...reportDetailFixture,
      sections: [{
        key: "thesis",
        title: "核心结论",
        content: "段落正文",
        status: "ok",
        missing_reason: null,
        citations: [
          { news_id: 1001, title: "ID 重复引用", source: "交易所" },
          { name: "规范化 重复引用", source: "provider a", time: "2026-07-19" },
          { id: "section-only", title: "段落独有引用" },
        ],
      }],
      citations: [
        { news_id: 1001, title: "ID 重复引用的报告副本", source: "其他来源" },
        { title: "  规范化   重复引用  ", provider: "Provider A", date: "2026-07-19" },
        { url: "https://example.test/report-only", title: "报告独有引用" },
        {},
      ],
    });

    render(<VerdictReport report={report} />);
    expect(screen.getAllByText("ID 重复引用")).toHaveLength(1);
    expect(screen.getAllByText("规范化 重复引用")).toHaveLength(1);
    expect(screen.getByText("段落独有引用")).toBeInTheDocument();
    expect(screen.getByText("报告引用")).toBeInTheDocument();
    expect(screen.getByText("报告独有引用")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "引用" })).not.toBeInTheDocument();
  });

  it("撤回态先行短路，正文、段落、引用、模型与置信度全部零泄露", () => {
    const report = reportDetailSchema.parse({
      ...reportRetractedFixture,
      status: "retracted",
      content_markdown: "LEAK_MARKDOWN",
      sections: [{
        key: "leak",
        title: "LEAK_SECTION",
        content: "LEAK_CONTENT",
        status: "ok",
        missing_reason: null,
        citations: [{ title: "LEAK_SECTION_CITATION" }],
      }],
      citations: [{ title: "LEAK_REPORT_CITATION" }],
      confidence: 0.99,
      model: "LEAK_MODEL",
    });

    render(<VerdictReport report={report} />);
    expect(screen.getByText("报告已撤回")).toBeInTheDocument();
    expect(screen.getByText("来源数据治理复核未通过")).toBeInTheDocument();
    expect(screen.getByText("07-18 10:00")).toBeInTheDocument();
    for (const leak of [
      "LEAK_MARKDOWN",
      "LEAK_SECTION",
      "LEAK_CONTENT",
      "LEAK_SECTION_CITATION",
      "LEAK_REPORT_CITATION",
      "LEAK_MODEL",
      "99%",
    ]) {
      expect(screen.queryByText(leak)).not.toBeInTheDocument();
    }
  });

  it("撤回原因与时间缺省时诚实显示未提供/破折号", () => {
    const report = reportDetailSchema.parse({ ...reportRetractedFixture, retracted_reason: null, retracted_at: null });
    render(<VerdictReport report={report} />);
    expect(screen.getByText("未提供")).toBeInTheDocument();
    expect(screen.getByText("—")).toBeInTheDocument();
  });
});
