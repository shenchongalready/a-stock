import { reportDetailSchema, type ReportDetail } from "@/api/schemas/reports";
import { reportRetractedFixture } from "@/api/msw/fixtures";
import { VerdictReport } from "./VerdictReport";

const base: ReportDetail = {
  id: 1,
  family_id: null,
  user_id: 1,
  portfolio_id: null,
  report_type: "stock_analysis",
  title: "贵州茅台 · 九段研判",
  file_path: null,
  status: "done",
  generated_at: "2026-06-25T01:30:00Z",
  created_at: "2026-06-25T01:30:00Z",
  content_markdown: "",
  confidence: 0.78,
  model: "claude-opus",
  audit_id: "audit-9f2",
  sector_digests: [], // FE-7 P2:schema default([]) 输出必填;个股研判无赛道要点

  sections: [
    {
      key: "thesis",
      title: "核心结论",
      status: "ok",
      missing_reason: null,
      content: "**买入观察**:基本面稳健,估值处于近 5 年 **35%** 分位。\n\n- 营收同比 +18%\n- 现金流充沛",
      citations: [{ title: "2024 年报:营收同比 +18%", source: "上交所" }],
    },
    {
      key: "valuation",
      title: "估值",
      status: "ok",
      missing_reason: null,
      content: "PE-TTM 28.4,低于行业中枢。",
      citations: [{ kind: "valuation", title: "估值分位 35%" }],
    },
  ],
  missing_sections: [],
};

export const Normal = () => (
  <div className="w-[44rem]">
    <VerdictReport report={base} />
  </div>
);

export const Degraded = () => (
  <div className="w-[44rem]">
    <VerdictReport
      report={{
        ...base,
        confidence: null,
        missing_sections: ["capital", "technical"],
        sections: [
          base.sections![0],
          { key: "capital", title: "资金面", status: "missing", missing_reason: "资金流数据不足(样本 < 5 日)", content: null, citations: [] },
        ],
      }}
    />
  </div>
);

export const Retracted = () => (
  <div className="w-full max-w-[44rem] p-sp-4">
    <VerdictReport report={reportDetailSchema.parse(reportRetractedFixture)} />
  </div>
);

export const ReportLevelCitations = () => (
  <div className="w-full max-w-[44rem] p-sp-4">
    <VerdictReport
      report={reportDetailSchema.parse({
        ...base,
        citations: [
          { news_id: 24062501, title: "贵州茅台 2024 年年度报告", source: "上交所", date: "2025-03-29" },
          { url: "https://example.test/industry", title: "白酒行业经营数据跟踪", provider: "研究数据源", time: "2026-06-24" },
        ],
      })}
    />
  </div>
);
