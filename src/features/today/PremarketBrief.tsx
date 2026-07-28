import { useState } from "react";
import { ChevronDown, ChevronUp } from "lucide-react";
import { Card, CardBody } from "@/components/data/Card";
import { DataBlock, EmptyState } from "@/components/ui/DataBlock";
import { Badge } from "@/components/ui/Badge";
import { Markdown } from "@/components/data/MarkdownLazy";
import { ConfidenceMeter } from "@/components/data/ConfidenceMeter";
import { CitationChip } from "@/components/data/CitationChip";
import { FreshnessBadge } from "@/components/data/FreshnessBadge";
import { citationSchema } from "@/api/schemas/citation";
import { usePremarketLatest } from "@/api/hooks/reports";
import type { ReportDetail, SectorDigest } from "@/api/schemas/reports";
import { cutoffTimePresentation, digestCiteToCitation, digestStatusMeta, reportDatePresentation, sectorLabel } from "./premarketDigest";

type SectorDigestsMeta = ReportDetail["sector_digests_meta"];
type ReportDates = ReportDetail["report_dates"];
type ReportScope = ReportDetail["scope"];

/** 长简报折叠阈值(字符):超过则限高 + 「展开全文」(真环境 LLM 降级会 dump 长文,别爆屏)。 */
const COLLAPSE_CHARS = 360;

/** 简报正文:短则直渲、长则限高折叠 + 展开/收起。 */
function BriefBody({ md }: { md: string }) {
  const [open, setOpen] = useState(false);
  const long = md.length > COLLAPSE_CHARS;
  if (!long) return <Markdown>{md}</Markdown>;
  return (
    <div className="flex flex-col gap-sp-2">
      <div className={open ? "" : "relative max-h-[168px] overflow-hidden"}>
        <Markdown>{md}</Markdown>
        {!open ? <div className="pointer-events-none absolute inset-x-0 bottom-0 h-12 bg-gradient-to-t from-card to-transparent" aria-hidden /> : null}
      </div>
      <button type="button" onClick={() => setOpen((v) => !v)} className="inline-flex items-center gap-sp-1 self-start text-xs font-medium text-brand hover:opacity-75">
        {open ? <>收起 <ChevronUp size={13} aria-hidden /></> : <>展开全文 <ChevronDown size={13} aria-hidden /></>}
      </button>
    </div>
  );
}

/**
 * FE-047 覆盖重构(★删「空则隐藏」老逻辑):sector_digests 现每结构赛道恒有一条,按 inner
 * status 五态分渲——ready 正常块在前;非 ready 赛道紧凑行归后(灰态/警报,**不隐藏**,
 * 结构覆盖 12/12 对用户可见)。顶部双覆盖率「N 赛道全扫 · M 个有实据观点」+ llm_omitted 警报。
 * FE-046 的 meta.degraded 仅留总失败兜底(digests 空 + degraded=true);存量旧报告
 * (端点 setdefault 空数组)保留真无料文案。
 */
export function SectorDigestSection({ digests, meta }: { digests: SectorDigest[]; meta?: SectorDigestsMeta }) {
  if (digests.length === 0) {
    if (meta?.degraded === true) {
      const reasons = meta.degrade_reasons ?? [];
      return (
        <div className="border-t border-hairline pt-sp-3">
          <p className="text-xs text-meta">赛道简报数据源暂时不可用,稍后重试——不影响简报主体。</p>
          {reasons.length > 0 ? (
            <ul className="mt-sp-1 flex flex-col gap-px text-[11px] text-meta">
              {[...new Set(reasons.map((reason) => reason.label))].map((label) => <li key={label}>{label}</li>)}
            </ul>
          ) : null}
        </div>
      );
    }
    return <p className="border-t border-hairline pt-sp-3 text-xs text-meta">今日无达标赛道简报。</p>;
  }
  const withMeta = digests.map((d, i) => ({ d, i, sm: digestStatusMeta(d.status, d.points.length > 0) }));
  const readyOnes = withMeta.filter((x) => x.sm === null);
  const restOnes = withMeta.flatMap((x) => (x.sm ? [{ d: x.d, i: x.i, sm: x.sm }] : []));
  const structural = meta?.structural_coverage;
  const evidence = meta?.evidence_backed_coverage;
  const omitted = meta?.llm_omitted ?? 0;
  return (
    <div className="flex flex-col gap-sp-2 border-t border-hairline pt-sp-3">
      <div className="flex flex-wrap items-center gap-sp-2">
        <span className="text-xs font-semibold text-secondary">赛道要点</span>
        {structural != null && evidence != null ? (
          <span className="text-[11px] text-meta">
            {structural.covered}/{structural.total} 赛道全扫 · {evidence.covered} 个有实据观点
          </span>
        ) : null}
        {omitted > 0 ? <Badge tone="warn">{omitted} 赛道模型漏答</Badge> : null}
      </div>
      {readyOnes.map(({ d, i }) => (
        <div key={`${d.sector}-${i}`} className="flex flex-col gap-sp-1">
          <span className="text-xs font-medium text-primary">{sectorLabel(d.sector)}</span>
          <ul className="flex flex-col gap-sp-1">
            {d.points.map((p, j) => (
              <li key={j} className="text-xs leading-relaxed text-secondary">
                {p.text}
                {p.cites.length > 0 ? (
                  <span className="ml-sp-1 inline-flex flex-wrap gap-sp-1 align-middle">
                    {p.cites.map((c) => (
                      <CitationChip key={String(c)} citation={digestCiteToCitation(c)} />
                    ))}
                  </span>
                ) : null}
              </li>
            ))}
          </ul>
        </div>
      ))}
      {restOnes.length > 0 ? (
        <div className="flex flex-col gap-sp-1">
          {restOnes.map(({ d, i, sm }) => (
            <div key={`${d.sector}-${i}`} className="flex flex-wrap items-center gap-sp-2 text-xs">
              <span className="font-medium text-secondary">{sectorLabel(d.sector)}</span>
              {sm.badge ? (
                <Badge tone="warn">{sm.label}</Badge>
              ) : (
                <span className={sm.tone === "warn" ? "text-warn" : "text-meta"}>{sm.label}</span>
              )}
              {d.reason ? <span className="text-[11px] text-meta">{d.reason}</span> : null}
            </div>
          ))}
        </div>
      ) : null}
    </div>
  );
}

/**
 * FE-049 双徽标(纯 props,story 可渲)。口径徽标:盘前红线——行情/涨跌幅是
 * market_data_as_of(上一已收盘交易日)收盘值非今日,用户必须一眼看出;null 不渲不造。
 * scope 徽标:system=调度产系统公共市场报告 / user=个人账户报告(两种性质不可无标混显)。
 */
export function PremarketProvenance({ dates, scope }: { dates?: ReportDates; scope?: ReportScope }) {
  const report = reportDatePresentation(dates?.report_date);
  const market = reportDatePresentation(dates?.market_data_as_of);
  const news = cutoffTimePresentation(dates?.news_cutoff_at);
  if (report.kind === "missing" && market.kind === "missing" && news.kind === "missing" && !scope) return null;
  return (
    <div className="flex flex-wrap items-center gap-sp-1">
      {scope ? <Badge tone="neutral">{scope === "system" ? "系统公共市场" : "个人账户"}</Badge> : null}
      {report.kind === "invalid" ? <Badge tone="neutral">报告时间异常</Badge> : null}
      {market.kind === "valid" ? <Badge tone="warn">{`行情截至 ${market.text}(上一交易日)`}</Badge> : null}
      {market.kind === "invalid" ? <Badge tone="neutral">行情时间异常</Badge> : null}
      {news.kind === "valid" ? <Badge tone="neutral">{`新闻截至 ${news.text}`}</Badge> : null}
      {news.kind === "invalid" ? <Badge tone="neutral">新闻时间异常</Badge> : null}
    </div>
  );
}

/** AI 盘前简报(PAGESPEC §1 `.dc 267`):结论 + 置信度 + 引用 + 赛道要点(FE-7 P2)。无引用不渲染断言、无置信度显未知;长文折叠。 */
export function PremarketBrief() {
  const q = usePremarketLatest();
  return (
    <Card>
      <CardBody className="flex flex-col gap-sp-3">
        <DataBlock
          query={q} skeletonHeight={700}
          isEmpty={(report) => report == null}
          empty={<EmptyState kind="action" title="今日简报待生成" description="到研究中心运行盘前简报" />}
          errorMessage="简报读取失败"
        >
          {(r) => {
            if (r == null) return null;
            const cites = (r.citations ?? [])
              .map((c) => citationSchema.safeParse(c))
              .filter((p) => p.success)
              .map((p) => p.data);
            return (
              <>
                <div className="flex items-center gap-sp-2">
                  <Badge tone="brand">AI 盘前简报</Badge>
                  <FreshnessBadge at={r.generated_at} className="ml-auto" />
                </div>
                <h3 className="text-base font-semibold leading-snug text-primary">{r.title}</h3>
                {/* FE-049 双徽标:时间口径(行情=昨收非今日)+ scope(系统公共/个人)。 */}
                <PremarketProvenance dates={r.report_dates} scope={r.scope} />
                <ConfidenceMeter value={r.confidence ?? null} />
                {r.content_markdown ? <BriefBody md={r.content_markdown} /> : null}
                {cites.length > 0 ? (
                  <div className="flex flex-wrap gap-sp-1 border-t border-hairline pt-sp-3">
                    {cites.map((c, i) => (
                      <CitationChip key={i} citation={c} />
                    ))}
                  </div>
                ) : null}
                {/* FE-047:赛道要点五态分渲 + 双覆盖率(空数组仅存量/总失败兜底)。 */}
                <SectorDigestSection digests={r.sector_digests} meta={r.sector_digests_meta} />
              </>
            );
          }}
        </DataBlock>
      </CardBody>
    </Card>
  );
}
