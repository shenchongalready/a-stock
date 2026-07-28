import { describe, it, expect } from "vitest";
import { writeFileSync } from "node:fs";
import type { z } from "zod";
// fixtures
import * as fx from "./fixtures";
import * as t from "./today-fixtures";
import * as s from "./symbol-fixtures";
import * as m from "./market-fixtures";
import * as dc from "./decision-fixtures";
import * as pf from "./portfolio-fixtures";
import * as lab from "./lab-fixtures";
import * as dsc from "./discover-fixtures";
import * as ops from "./ops-fixtures";
import * as asyncTasks from "./async-task-fixtures";
// schemas
import { authUserSchema } from "../schemas/auth";
import { accountOverviewSchema } from "../schemas/accounts";
import { actionQueueItemSchema, actionQueueGroupedSchema, tradePlanSchema, decisionJournalSchema, alertRulePageSchema, shadowAccountSchema } from "../schemas/decision";
import { watchlistRowSchema } from "../schemas/watchlist";
import { holdingsNewsSchema, newsRowSchema } from "../schemas/news";
import { industryFundFlowSchema, marketBreadthSchema, hotStockSchema, hotConceptSchema, eventChainSchema, macroEventProbabilitiesSchema } from "../schemas/market";
import { shadowDispatchSchema, shadowTaskSchema } from "../hooks/decision";
import { realtimeQuoteSchema } from "../schemas/quotes";
import { intradayResponseSchema, dailyQuoteRowSchema, riskScoreSchema, valuationVerdictSchema, valuationPercentileSchema, stockInfoSchema, factorSnapshotSchema, fundFlowSchema, dragonTigerRowSchema, eventImpactSchema, announcementInsightSchema, industryComparisonSchema, llmChatResponseSchema, technicalSignalsSchema } from "../schemas/symbol";
import { stockChainMappingsSchema } from "../schemas/mapping";
import { financialIndicatorRowSchema, financialTrendsSchema } from "../schemas/financial";
import { investmentAccountSchema, positionRowSchema, ledgerRowSchema, cashFlowRowSchema, portfolioReviewPageSchema, backtestSchema, riskSnapshotSchema, attributionSchema, rebalanceSchema, portfolioValuationSchema, portfolioValuationPercentileSchema } from "../schemas/portfolio";
import { reportRowSchema, reportDetailSchema, reportListWithFirstDetailSchema } from "../schemas/reports";
import { researchSignalsSchema, marketRegimeSchema, researchTaskSchema, factorConclusionsSchema, eventConclusionsSchema, recommendationRowSchema, recommendationStatsSchema } from "../schemas/research";
import { quantFactorCatalogSchema, benchTaskSchema, backtestRunsListSchema, quantBacktestRunLookupSchema } from "../schemas/quant";
import { reportReadinessSchema } from "../schemas/reportReadiness";
import { autoThemeCandidatePageSchema, screenerResponseSchema, themeSchema, watchlistGroupSchema, themeMemberSchema } from "../schemas/discover";
import { opsDashboardSchema, dataSourcesHealthSchema, dataSyncStrategySchema, coverageSnapshotSchema, coverageRefreshDispatchSchema, coverageRefreshTaskSchema, schedulerStatusSchema, schedulerRunSchema, notificationChannelSchema, notificationLogSchema, instrumentSchema, auditLogSchema, llmCallSchema, llmProviderRegistrySchema, llmProfileSchema, tushareConfigSchema, authSessionSchema } from "../schemas/ops";
import { asyncTaskConflictResponseSchema, asyncTaskDispatchSchema, asyncTaskStatusSchema } from "../schemas/tasks";

/**
 * FE-QA-AUDIT-TESTHONESTY ①:MSW fixture ↔ zod schema 全量对账(治五假绿同源)。
 * mode: whole = hook 用 parseOr/parseStrict(整体过);list = hook 用 unwrapList(逐项过·记 skip)。
 * 输出对账表 JSON 到 screenshots/fe-qa-audit-testhonesty/(证据),断言不设卡(审计车出发现不拦 gate)。
 */
type Case = { endpoint: string; fixture: string; schema: z.ZodTypeAny; data: unknown; mode: "whole" | "list" };

const CASES: Case[] = [
  { endpoint: "GET /auth/me", fixture: "t.authMeFixture", schema: authUserSchema, data: t.authMeFixture, mode: "whole" },
  { endpoint: "GET /investment-accounts/overview", fixture: "t.accountOverviewFixture", schema: accountOverviewSchema, data: t.accountOverviewFixture, mode: "whole" },
  { endpoint: "GET /action-queue", fixture: "t.actionQueueFixture", schema: actionQueueItemSchema, data: t.actionQueueFixture, mode: "list" },
  { endpoint: "GET /action-queue?group_by=lifecycle", fixture: "t.actionQueueGroupedFixture", schema: actionQueueGroupedSchema, data: t.actionQueueGroupedFixture, mode: "whole" },
  { endpoint: "GET /trade-plans", fixture: "t.tradePlansFixture", schema: tradePlanSchema, data: t.tradePlansFixture, mode: "list" },
  { endpoint: "GET /watchlist", fixture: "t.watchlistFixture", schema: watchlistRowSchema, data: t.watchlistFixture, mode: "list" },
  { endpoint: "GET /news/holdings", fixture: "t.holdingsNewsFixture", schema: holdingsNewsSchema, data: t.holdingsNewsFixture, mode: "whole" },
  { endpoint: "GET /news", fixture: "t.newsFixture", schema: newsRowSchema, data: t.newsFixture, mode: "list" },
  { endpoint: "GET /news?match_method=targeted_fetch", fixture: "t.targetedNewsFixture", schema: newsRowSchema, data: t.targetedNewsFixture, mode: "list" },
  { endpoint: "GET /market/industry-fund-flow", fixture: "t.industryFundFlowFixture", schema: industryFundFlowSchema, data: t.industryFundFlowFixture, mode: "whole" },
  { endpoint: "GET /market/industry-fund-flow [degraded]", fixture: "t.industryFundFlowDegradedFixture", schema: industryFundFlowSchema, data: t.industryFundFlowDegradedFixture, mode: "whole" },
  { endpoint: "GET /market/industry-fund-flow [stale]", fixture: "t.industryFundFlowStaleFixture", schema: industryFundFlowSchema, data: t.industryFundFlowStaleFixture, mode: "whole" },
  { endpoint: "GET /market/industry-fund-flow [unavailable]", fixture: "t.industryFundFlowUnavailableFixture", schema: industryFundFlowSchema, data: t.industryFundFlowUnavailableFixture, mode: "whole" },
  { endpoint: "GET /quote/realtime", fixture: "t.realtimeForCodes(['600519.SH'])", schema: realtimeQuoteSchema, data: t.realtimeForCodes(["600519.SH"]), mode: "list" },
  { endpoint: "GET /quote/intraday/:code", fixture: "s.intradayFixture", schema: intradayResponseSchema, data: s.intradayFixture, mode: "whole" },
  { endpoint: "GET /stocks/:code/daily-quotes", fixture: "s.dailyFixture", schema: dailyQuoteRowSchema, data: s.dailyFixture, mode: "list" },
  { endpoint: "GET /market/daily-quotes/batch", fixture: "t.dailyQuotesBatchFixture", schema: dailyQuoteRowSchema, data: t.dailyQuotesBatchFixture, mode: "list" },
  { endpoint: "GET /analytics/stocks/:code/risk-score", fixture: "s.riskScoreFixture", schema: riskScoreSchema, data: s.riskScoreFixture, mode: "whole" },
  { endpoint: "GET /analytics/stocks/:code/valuation-verdict", fixture: "s.valuationVerdictFixture", schema: valuationVerdictSchema, data: s.valuationVerdictFixture, mode: "whole" },
  { endpoint: "GET /analytics/stocks/:code/valuation-percentile", fixture: "s.valuationPercentileFixture", schema: valuationPercentileSchema, data: s.valuationPercentileFixture, mode: "whole" },
  { endpoint: "GET /analytics/portfolio/valuation-percentile", fixture: "t.portfolioValuationPercentileFixture", schema: portfolioValuationPercentileSchema, data: t.portfolioValuationPercentileFixture, mode: "whole" },
  { endpoint: "GET /analytics/stocks/:code/financial-trends", fixture: "s.financialTrendsFixture", schema: financialTrendsSchema, data: s.financialTrendsFixture, mode: "whole" },
  { endpoint: "GET /analytics/stocks/:code/chain-mappings", fixture: "s.chainMappingsFixture", schema: stockChainMappingsSchema, data: s.chainMappingsFixture, mode: "whole" },
  { endpoint: "GET /analytics/stocks/:code/factors", fixture: "s.factorSnapshotFixture", schema: factorSnapshotSchema, data: s.factorSnapshotFixture, mode: "whole" },
  { endpoint: "GET /quote/fund-flow/:code", fixture: "s.fundFlowFixture", schema: fundFlowSchema, data: s.fundFlowFixture, mode: "whole" },
  { endpoint: "GET /analytics/stocks/:code/announcement-insights", fixture: "s.announcementInsightsFixture", schema: announcementInsightSchema, data: s.announcementInsightsFixture, mode: "list" },
  { endpoint: "GET /analytics/stocks/:code/industry-comparison", fixture: "s.industryComparisonFixture", schema: industryComparisonSchema, data: s.industryComparisonFixture, mode: "whole" },
  { endpoint: "GET /research/stocks/:code/signals", fixture: "s.researchSignalsFixture", schema: researchSignalsSchema, data: s.researchSignalsFixture, mode: "whole" },
  { endpoint: "GET /stocks/:code", fixture: "s.stockInfoFixture", schema: stockInfoSchema, data: s.stockInfoFixture, mode: "whole" },
  { endpoint: "POST /stocks/:code/analyze/async", fixture: "asyncTasks.stockAnalysisDispatchFixture", schema: asyncTaskDispatchSchema, data: asyncTasks.stockAnalysisDispatchFixture, mode: "whole" },
  { endpoint: "POST async dispatch [409]", fixture: "asyncTasks.asyncTaskConflictFixture", schema: asyncTaskConflictResponseSchema, data: asyncTasks.asyncTaskConflictFixture, mode: "whole" },
  { endpoint: "GET /tasks/{id} [stock analysis]", fixture: "asyncTasks.stockAnalysisTaskDoneFixture", schema: asyncTaskStatusSchema, data: asyncTasks.stockAnalysisTaskDoneFixture, mode: "whole" },
  { endpoint: "GET /technical/:code/signals", fixture: "t.technicalSignalsFixture", schema: technicalSignalsSchema, data: t.technicalSignalsFixture, mode: "whole" },
  { endpoint: "GET /analytics/market/breadth", fixture: "t.marketBreadthFixture", schema: marketBreadthSchema, data: t.marketBreadthFixture, mode: "whole" },
  { endpoint: "GET /market/dragon-tiger", fixture: "s.dragonTigerFixture", schema: dragonTigerRowSchema, data: s.dragonTigerFixture, mode: "list" },
  { endpoint: "GET /events/by-stock/:code", fixture: "s.eventsByStockFixture", schema: eventImpactSchema, data: s.eventsByStockFixture, mode: "list" },
  { endpoint: "POST /llm/chat", fixture: "s.llmChatFixture", schema: llmChatResponseSchema, data: s.llmChatFixture, mode: "whole" },
  { endpoint: "GET /hot/stocks", fixture: "m.hotStocksFixture", schema: hotStockSchema, data: m.hotStocksFixture, mode: "list" },
  { endpoint: "GET /hot/concepts", fixture: "m.hotConceptsFixture", schema: hotConceptSchema, data: m.hotConceptsFixture, mode: "list" },
  { endpoint: "GET /events/chains", fixture: "m.eventChainsFixture", schema: eventChainSchema, data: m.eventChainsFixture, mode: "list" },
  { endpoint: "GET /macro/event-probabilities", fixture: "t.macroEventProbabilitiesFixture", schema: macroEventProbabilitiesSchema, data: t.macroEventProbabilitiesFixture, mode: "whole" },
  { endpoint: "GET /decision-journal", fixture: "dc.decisionJournalFixture", schema: decisionJournalSchema, data: dc.decisionJournalFixture, mode: "whole" },
  { endpoint: "GET /alert-rules", fixture: "dc.alertRulePageFixture", schema: alertRulePageSchema, data: dc.alertRulePageFixture, mode: "whole" },
  { endpoint: "GET /shadow-account/:id", fixture: "dc.shadowAccountFixture", schema: shadowAccountSchema, data: dc.shadowAccountFixture, mode: "whole" },
  { endpoint: "GET /investment-accounts", fixture: "pf.investmentAccountsFixture", schema: investmentAccountSchema, data: pf.investmentAccountsFixture, mode: "list" },
  { endpoint: "GET /investment-accounts/positions", fixture: "pf.positionsFixture", schema: positionRowSchema, data: pf.positionsFixture, mode: "list" },
  { endpoint: "GET /investment-accounts/trades", fixture: "pf.ledgerFixture", schema: ledgerRowSchema, data: pf.ledgerFixture, mode: "list" },
  { endpoint: "GET /investment-accounts/cash-flows", fixture: "pf.cashFlowsFixture", schema: cashFlowRowSchema, data: pf.cashFlowsFixture, mode: "list" },
  { endpoint: "GET /investment-accounts/reviews", fixture: "pf.reviewsFixture", schema: portfolioReviewPageSchema, data: pf.reviewsFixture, mode: "whole" },
  { endpoint: "GET /analytics/portfolio/backtest", fixture: "pf.portfolioBacktestFixture", schema: backtestSchema, data: pf.portfolioBacktestFixture, mode: "whole" },
  { endpoint: "GET /analytics/portfolio/risk-snapshot", fixture: "pf.riskSnapshotFixture", schema: riskSnapshotSchema, data: pf.riskSnapshotFixture, mode: "whole" },
  { endpoint: "GET /analytics/portfolio/attribution", fixture: "pf.attributionFixture", schema: attributionSchema, data: pf.attributionFixture, mode: "whole" },
  { endpoint: "GET /analytics/portfolio/rebalance", fixture: "pf.rebalanceFixture", schema: rebalanceSchema, data: pf.rebalanceFixture, mode: "whole" },
  { endpoint: "GET /analytics/portfolio/valuation", fixture: "fx.portfolioValuationFixture", schema: portfolioValuationSchema, data: fx.portfolioValuationFixture, mode: "whole" },
  { endpoint: "GET /reports", fixture: "lab.reportsListFixture", schema: reportRowSchema, data: lab.reportsListFixture, mode: "list" },
  { endpoint: "GET /reports?include_first_detail=true", fixture: "lab.reportsWithFirstDetailFixture", schema: reportListWithFirstDetailSchema, data: lab.reportsWithFirstDetailFixture, mode: "whole" },
  { endpoint: "GET /reports/premarket/latest", fixture: "fx.premarketBriefFixture", schema: reportDetailSchema, data: fx.premarketBriefFixture, mode: "whole" },
  { endpoint: "GET /reports/premarket/latest(degraded)", fixture: "fx.premarketBriefDegradedFixture", schema: reportDetailSchema, data: fx.premarketBriefDegradedFixture, mode: "whole" },
  { endpoint: "GET /reports/:id", fixture: "fx.reportDetailFixture", schema: reportDetailSchema, data: fx.reportDetailFixture, mode: "whole" },
  { endpoint: "GET /reports/:id [retracted]", fixture: "fx.reportRetractedFixture", schema: reportDetailSchema, data: fx.reportRetractedFixture, mode: "whole" },
  { endpoint: "GET /recommendations", fixture: "lab.recsListFixture", schema: recommendationRowSchema, data: lab.recsListFixture, mode: "list" },
  { endpoint: "GET /recommendations/stats", fixture: "lab.recommendationStatsFixture", schema: recommendationStatsSchema, data: lab.recommendationStatsFixture, mode: "whole" },
  { endpoint: "GET /tasks", fixture: "lab.researchTasksFixture", schema: researchTaskSchema, data: lab.researchTasksFixture, mode: "list" },
  { endpoint: "GET /tasks/:id", fixture: "lab.benchTaskResultFixture", schema: benchTaskSchema, data: lab.benchTaskResultFixture, mode: "whole" },
  { endpoint: "GET /analytics/research/factor-conclusions", fixture: "lab.factorConclusionsFixture", schema: factorConclusionsSchema, data: lab.factorConclusionsFixture, mode: "whole" },
  { endpoint: "GET /analytics/research/event-conclusions", fixture: "lab.eventConclusionsFixture", schema: eventConclusionsSchema, data: lab.eventConclusionsFixture, mode: "whole" },
  { endpoint: "GET /analytics/report-readiness/scan", fixture: "lab.readinessFixture", schema: reportReadinessSchema, data: lab.readinessFixture, mode: "whole" },
  { endpoint: "GET /quant/factors", fixture: "lab.quantFactorsFixture", schema: quantFactorCatalogSchema, data: lab.quantFactorsFixture, mode: "whole" },
  { endpoint: "GET /quant/backtest/runs", fixture: "lab.backtestRunsListFixture", schema: backtestRunsListSchema, data: lab.backtestRunsListFixture, mode: "whole" },
  { endpoint: "GET /quant/backtest/runs/:id", fixture: "lab.backtestRunFixture", schema: quantBacktestRunLookupSchema, data: lab.backtestRunFixture, mode: "whole" },
  { endpoint: "GET /analytics/market/regime", fixture: "lab.regimeFixture", schema: marketRegimeSchema, data: lab.regimeFixture, mode: "whole" },
  { endpoint: "GET /iwencai/query", fixture: "dsc.screenerResponseFixture", schema: screenerResponseSchema, data: dsc.screenerResponseFixture, mode: "whole" },
  { endpoint: "GET /iwencai/query(NEED_CONFIG)", fixture: "dsc.screenerNeedConfigFixture", schema: screenerResponseSchema, data: dsc.screenerNeedConfigFixture, mode: "whole" },
  { endpoint: "POST /shadow-account/analyze(dispatch)", fixture: "dc.shadowAnalyzeDispatchFixture", schema: shadowDispatchSchema, data: dc.shadowAnalyzeDispatchFixture, mode: "whole" },
  { endpoint: "GET /tasks/{id}(shadow done)", fixture: "dc.shadowTaskDoneFixture", schema: shadowTaskSchema, data: dc.shadowTaskDoneFixture, mode: "whole" },
  { endpoint: "GET /themes", fixture: "dsc.themesFixture", schema: themeSchema, data: dsc.themesFixture, mode: "list" },
  { endpoint: "GET /admin/themes/auto-candidates", fixture: "dsc.autoThemeCandidatePageFixture", schema: autoThemeCandidatePageSchema, data: dsc.autoThemeCandidatePageFixture, mode: "whole" },
  { endpoint: "GET /themes/:id/members", fixture: "dsc.themeMembersFixture", schema: themeMemberSchema, data: dsc.themeMembersFixture, mode: "list" },
  { endpoint: "GET /watchlist-groups", fixture: "dsc.watchlistGroupsFixture", schema: watchlistGroupSchema, data: dsc.watchlistGroupsFixture, mode: "list" },
  { endpoint: "GET /admin/ops/dashboard", fixture: "ops.opsDashboardFixture", schema: opsDashboardSchema, data: ops.opsDashboardFixture, mode: "whole" },
  { endpoint: "GET /admin/data-sources/health", fixture: "ops.dataSourcesFixture", schema: dataSourcesHealthSchema, data: ops.dataSourcesFixture, mode: "whole" },
  { endpoint: "GET /admin/data-sync/strategy [snapshot]", fixture: "ops.dataSyncStrategyFixture", schema: dataSyncStrategySchema, data: ops.dataSyncStrategyFixture, mode: "whole" },
  { endpoint: "GET /admin/data-sync/strategy [null]", fixture: "ops.dataSyncStrategyNullAuditFixture", schema: dataSyncStrategySchema, data: ops.dataSyncStrategyNullAuditFixture, mode: "whole" },
  { endpoint: "GET /admin/data-sync/coverage-snapshot", fixture: "ops.dataSyncCoverageFixture", schema: coverageSnapshotSchema, data: ops.dataSyncCoverageFixture, mode: "whole" },
  { endpoint: "POST /admin/data-sync/coverage-snapshot/async", fixture: "ops.coverageRefreshDispatchFixture", schema: coverageRefreshDispatchSchema, data: ops.coverageRefreshDispatchFixture, mode: "whole" },
  { endpoint: "POST /admin/data-sync/catch-up/async", fixture: "asyncTasks.catchUpDispatchFixture", schema: asyncTaskDispatchSchema, data: asyncTasks.catchUpDispatchFixture, mode: "whole" },
  { endpoint: "GET /tasks/{id} [coverage running]", fixture: "ops.coverageRefreshTaskRunningFixture", schema: coverageRefreshTaskSchema, data: ops.coverageRefreshTaskRunningFixture, mode: "whole" },
  { endpoint: "GET /tasks/{id} [coverage done]", fixture: "ops.coverageRefreshTaskDoneFixture", schema: coverageRefreshTaskSchema, data: ops.coverageRefreshTaskDoneFixture, mode: "whole" },
  { endpoint: "GET /scheduler/status", fixture: "ops.schedulerStatusFixture", schema: schedulerStatusSchema, data: ops.schedulerStatusFixture, mode: "whole" },
  { endpoint: "GET /scheduler/runs", fixture: "ops.schedulerRunsFixture", schema: schedulerRunSchema, data: ops.schedulerRunsFixture, mode: "list" },
  { endpoint: "GET /notifications/channels", fixture: "ops.notificationChannelsFixture", schema: notificationChannelSchema, data: ops.notificationChannelsFixture, mode: "list" },
  { endpoint: "GET /notifications/logs", fixture: "ops.notificationHistoryFixture", schema: notificationLogSchema, data: ops.notificationHistoryFixture, mode: "list" },
  { endpoint: "GET /instruments", fixture: "ops.instrumentsFixture", schema: instrumentSchema, data: ops.instrumentsFixture, mode: "list" },
  { endpoint: "GET /admin/audit-logs", fixture: "ops.auditLogsFixture", schema: auditLogSchema, data: ops.auditLogsFixture, mode: "list" },
  { endpoint: "GET /llm/calls", fixture: "ops.llmCallsFixture", schema: llmCallSchema, data: ops.llmCallsFixture, mode: "list" },
  { endpoint: "GET /config/llm/providers", fixture: "ops.llmProviderRegistryFixture", schema: llmProviderRegistrySchema, data: ops.llmProviderRegistryFixture, mode: "whole" },
  { endpoint: "GET /config/llm/profiles", fixture: "ops.llmProfilesFixture", schema: llmProfileSchema, data: ops.llmProfilesFixture, mode: "list" },
  { endpoint: "GET /config/llm/profiles [configured]", fixture: "ops.llmProfileConfiguredFixture", schema: llmProfileSchema, data: ops.llmProfileConfiguredFixture, mode: "whole" },
  { endpoint: "GET /config/system/tushare", fixture: "ops.tushareConfigFixture", schema: tushareConfigSchema, data: ops.tushareConfigFixture, mode: "whole" },
  { endpoint: "GET /auth/sessions", fixture: "ops.authSessionsFixture", schema: authSessionSchema, data: ops.authSessionsFixture, mode: "list" },
  { endpoint: "GET /stocks/:code/financial-indicators", fixture: "[fx.financialIndicatorFixture]", schema: financialIndicatorRowSchema, data: [fx.financialIndicatorFixture], mode: "list" },
];

// list 信封解包(镜像 client.unwrapList 的取数逻辑:数组直用,{items|results|data} 取内层)
function pickList(data: unknown): unknown[] | null {
  if (Array.isArray(data)) return data;
  if (data && typeof data === "object") {
    for (const k of ["items", "results", "data", "rows"]) {
      const v = (data as Record<string, unknown>)[k];
      if (Array.isArray(v)) return v;
    }
  }
  return null;
}

describe("审计①:MSW fixture ↔ zod 全量对账(输出对账表·不拦 gate)", () => {
  it("reconcile all", () => {
    const rows: Array<Record<string, unknown>> = [];
    for (const c of CASES) {
      if (!c.schema) {
        rows.push({ endpoint: c.endpoint, fixture: c.fixture, mode: c.mode, ok: false, issues: ["schema import undefined(配对表名字错)"] });
        continue;
      }
      if (c.mode === "whole") {
        const r = c.schema.safeParse(c.data);
        rows.push({ endpoint: c.endpoint, fixture: c.fixture, mode: c.mode, ok: r.success, issues: r.success ? [] : r.error.issues.slice(0, 3).map((i) => `${i.path.join(".")}: ${i.message}`) });
      } else {
        const list = pickList(c.data);
        if (!list) {
          rows.push({ endpoint: c.endpoint, fixture: c.fixture, mode: c.mode, ok: false, issues: ["fixture 非数组/无信封列表"] });
          continue;
        }
        const bad = list.map((item, i) => ({ i, r: c.schema.safeParse(item) })).filter((x) => !x.r.success);
        rows.push({
          endpoint: c.endpoint, fixture: c.fixture, mode: c.mode,
          ok: bad.length === 0, total: list.length, skipped: bad.length,
          issues: bad.slice(0, 3).map((x) => `item[${x.i}] ${(x.r as { error: z.ZodError }).error.issues[0]?.path.join(".")}: ${(x.r as { error: z.ZodError }).error.issues[0]?.message}`),
        });
      }
    }
    const fails = rows.filter((r) => !r.ok);
    console.log(`对账 ${rows.length} 对:PASS ${rows.length - fails.length} / FAIL ${fails.length}`);
    writeFileSync("screenshots/fe-qa-audit-testhonesty/msw-schema-reconcile.json", JSON.stringify({ total: rows.length, fails: fails.length, rows }, null, 2));
    // 补审②固化:对账全绿后转真守卫——任何 fixture↔schema 漂移(整体 parse 失败或 list 逐项 skip)即红。
    expect(fails).toEqual([]);
  });
});
