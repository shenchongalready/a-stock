import { describe, it, expect } from "vitest";
import { render, screen } from "@testing-library/react";
import { SectorDigestSection, PremarketProvenance } from "./PremarketBrief";
import { premarketBriefFixture, premarketBriefDegradedFixture } from "@/api/msw/fixtures";
import { reportDetailSchema } from "@/api/schemas/reports";

/**
 * FE-047 五态分渲(★红线:非 ready 赛道不隐藏——结构覆盖 12/12 对用户可见)
 * + FE-049 双徽标(口径 null 不渲不造)。fixture 即镜像样本(12 条五态)。
 */
const parsed = reportDetailSchema.parse(premarketBriefFixture);

describe("SectorDigestSection · FE-047 五态分渲 + 双覆盖率", () => {
  it("12 结构赛道全部可见:ready 渲 points,非 ready 渲灰态/警报行(不隐藏)", () => {
    render(<SectorDigestSection digests={parsed.sector_digests} meta={parsed.sector_digests_meta} />);
    // ready 块(4 个)正常渲观点。
    expect(screen.getByText("AI / 大模型")).toBeInTheDocument();
    expect(screen.getByText(/算力补贴细则落地/)).toBeInTheDocument();
    // 非 ready 赛道名不消失(空则隐藏老逻辑已删)。
    for (const label of ["机器人 / 自动化", "能源 / 新能源", "生物医药 / 健康", "航天 / 太空", "网络安全", "消费电子 / 数码", "财经 / 宏观", "科学 / 前沿"]) {
      expect(screen.getByText(label)).toBeInTheDocument();
    }
    // 灰态两种文案可区分:诚实弃权 vs 新闻未达门槛。
    expect(screen.getAllByText("暂无可执行信号").length).toBeGreaterThan(0);
    expect(screen.getAllByText("证据不足(新闻未达门槛)").length).toBeGreaterThan(0);
    // llm_omitted 警报徽标(我方质量漏·更醒目)+ invalid_citations 文案。
    expect(screen.getByText("模型漏答 · 质量警报")).toBeInTheDocument();
    expect(screen.getByText("引用校验未过")).toBeInTheDocument();
    // reason 附注透传(后端真文案,非前端造)。
    expect(screen.getByText("模型两轮均未返回该赛道(质量哨兵)")).toBeInTheDocument();
  });

  it("顶部双覆盖率「12/12 赛道全扫 · 4 个有实据观点」+ llm_omitted>0 警报计数", () => {
    render(<SectorDigestSection digests={parsed.sector_digests} meta={parsed.sector_digests_meta} />);
    expect(screen.getByText(/12\/12 赛道全扫 · 4 个有实据观点/)).toBeInTheDocument();
    expect(screen.getByText("1 赛道模型漏答")).toBeInTheDocument();
  });

  it("空数组兜底两态保留:degraded=true 总失败文案 / false 存量真无料文案(禁同文案)", () => {
    const dg = reportDetailSchema.parse(premarketBriefDegradedFixture);
    const { unmount } = render(<SectorDigestSection digests={dg.sector_digests} meta={dg.sector_digests_meta} />);
    expect(screen.getByText(/赛道简报数据源暂时不可用/)).toBeInTheDocument();
    unmount();
    render(<SectorDigestSection digests={[]} meta={{ degraded: false, degrade_reasons: [] }} />);
    expect(screen.getByText("今日无达标赛道简报。")).toBeInTheDocument();
  });
});

describe("PremarketProvenance · FE-049 双徽标(null 不渲不造)", () => {
  it("全量:scope 系统公共市场 + 行情截至(上一交易日)+ 新闻截至", () => {
    render(<PremarketProvenance dates={parsed.report_dates} scope={parsed.scope} />);
    expect(screen.getByText("系统公共市场")).toBeInTheDocument();
    expect(screen.getByText("行情截至 2026-06-25(上一交易日)")).toBeInTheDocument();
    expect(screen.getByText("新闻截至 2026-06-26 07:30")).toBeInTheDocument();
  });

  it("market_data_as_of null → 不渲行情半句(不造);scope user → 个人账户", () => {
    render(<PremarketProvenance dates={{ report_date: "2026-06-26", market_data_as_of: null, news_cutoff_at: "2026-06-26T07:30:00+08:00" }} scope="user" />);
    expect(screen.queryByText(/行情截至/)).toBeNull();
    expect(screen.getByText("个人账户")).toBeInTheDocument();
  });

  it("report_dates/scope 全缺(旧报告)→ 整行不渲", () => {
    const { container } = render(<PremarketProvenance dates={null} scope={null} />);
    expect(container.firstChild).toBeNull();
  });

  it("坏字段各自显中性异常，合法字段与 scope 保留且 raw 不入 DOM", () => {
    const badMarket = "RAW-BAD-MARKET-016B";
    const badReport = "RAW-BAD-REPORT-016B";
    const parsedBad = reportDetailSchema.parse({
      ...premarketBriefFixture,
      report_dates: {
        report_date: badReport,
        market_data_as_of: badMarket,
        news_cutoff_at: "2026-06-25T23:30:00Z",
      },
    });
    render(<PremarketProvenance dates={parsedBad.report_dates} scope={parsedBad.scope} />);
    expect(screen.getByText("系统公共市场")).toBeInTheDocument();
    expect(screen.getByText("报告时间异常")).toBeInTheDocument();
    expect(screen.getByText("行情时间异常")).toBeInTheDocument();
    expect(screen.getByText("新闻截至 2026-06-26 07:30")).toBeInTheDocument();
    expect(screen.queryByText(badMarket)).toBeNull();
    expect(screen.queryByText(badReport)).toBeNull();
  });
});

describe("reports schema · FE-047/049 nullish 防御(047 后端 B 车中 / 049 待 ff)", () => {
  it("旧契约报文(无 status/meta 新键/report_dates/scope)parse 通过", () => {
    const legacy = {
      ...premarketBriefFixture,
      sector_digests: [{ sector: "ai", points: [{ text: "旧形观点", cites: [1] }] }],
      sector_digests_meta: { degraded: false, degrade_reasons: [] },
      report_dates: undefined,
      scope: undefined,
    };
    const r = reportDetailSchema.parse(legacy);
    expect(r.sector_digests[0].status).toBeUndefined();
    expect(r.report_dates).toBeUndefined();
    expect(r.scope).toBeUndefined();
  });

  it("新契约报文:五态字面/双覆盖率/scope 枚举全 parse;evidence 数与 ready 数一致(镜像自洽)", () => {
    expect(parsed.sector_digests).toHaveLength(12);
    const readyCount = parsed.sector_digests.filter((d) => d.status === "ready").length;
    expect(parsed.sector_digests_meta?.evidence_backed_coverage?.covered).toBe(readyCount);
    expect(parsed.sector_digests_meta?.structural_coverage).toEqual({ covered: 12, total: 12 });
    expect(parsed.sector_digests_meta?.llm_omitted).toBe(1);
    expect(parsed.scope).toBe("system");
  });

  it.each([
    ["report_date", "2025-02-29"],
    ["market_data_as_of", false],
    ["news_cutoff_at", "2026-06-26T24:00:00"],
  ] as const)("装饰字段 %s 坏值不放倒 ReportDetail", (field, value) => {
    const result = reportDetailSchema.safeParse({
      ...premarketBriefFixture,
      report_dates: { ...premarketBriefFixture.report_dates, [field]: value },
    });
    expect(result.success).toBe(true);
    if (result.success) expect(result.data.report_dates?.[field]).toEqual({ kind: "invalid_report_provenance" });
  });

  it("report_dates 容器非法也只降 provenance，不放倒正文", () => {
    const result = reportDetailSchema.safeParse({ ...premarketBriefFixture, report_dates: true });
    expect(result.success).toBe(true);
    if (result.success) {
      expect(result.data.content_markdown).toBe(premarketBriefFixture.content_markdown);
      expect(result.data.report_dates?.news_cutoff_at).toEqual({ kind: "invalid_report_provenance" });
    }
  });
});
