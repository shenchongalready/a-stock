import { http, HttpResponse } from "msw";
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

/** 契约 mock 路由(/api 前缀对齐 client API_BASE)。后端没起也能跑页面/测试。字段对齐 FE-HANDOFF-029。 */
let shadowTaskPolls = 0; // R2 ③ 两拍计数(每次 worker 重载归零)
let biasTaskPolls = 0; // FE-AUDIT-008A 上传后只轮询响应 task.id
let coverageTaskPolls = 0; // FE-050 coverage snapshot 刷新:running → succeeded
let backtestTaskPolls = 0; // FE-F3 P1-01:running → succeeded 后再取嵌套 run
let alertRules = dc.alertRulesFixture.map((rule) => ({ ...rule }));
let themes: Array<Record<string, unknown>> = dsc.themesFixture.map((theme) => ({ ...theme }));
let autoThemeCandidates: Array<Record<string, unknown>> = dsc.autoThemeCandidatesFixture.map((theme) => ({ ...theme }));
let themeMembers: Array<Record<string, unknown>> = dsc.themeMembersFixture.map((member) => ({ ...member }));
let watchlistGroups: Array<Record<string, unknown>> = dsc.watchlistGroupsFixture.map((group) => ({ ...group }));
let watchlistItems: Array<Record<string, unknown>> = t.watchlistFixture.map((item) => ({ ...item }));
let llmProfiles: Array<Record<string, unknown>> = ops.llmProfilesFixture.map((profile) => ({ ...profile as Record<string, unknown> }));

export const handlers = [
  // 鉴权(MSW 模式视为已登录:/auth/me 返用户)
  http.get("/api/auth/me", () => HttpResponse.json(t.authMeFixture)),
  http.get("/api/auth/status", () => HttpResponse.json({ enabled: true, required: true, bootstrap_required: false })),
  http.post("/api/auth/logout", () => HttpResponse.json({ ok: true })),

  // 今日页
  http.get("/api/investment-accounts/overview", () => HttpResponse.json(t.accountOverviewFixture)),
  // S2 · K-3:group_by=lifecycle → 分组;无参保持 flat(不破旧调用,镜像后端双形态)。
  http.get("/api/action-queue", ({ request }) =>
    HttpResponse.json(new URL(request.url).searchParams.get("group_by") === "lifecycle" ? t.actionQueueGroupedFixture : t.actionQueueFixture),
  ),
  http.post("/api/action-queue/:id/ack", ({ params }) => HttpResponse.json({ id: Number(params.id), status: "ACKED" })),
  http.post("/api/action-queue/:id/resolve", ({ params }) => HttpResponse.json({ id: Number(params.id), status: "DONE" })),
  // FE-F3 P1-07:镜像服务端 `status = :status` 单值精确过滤(_upper 归一)——宽 mock 无视参数恒返
  // 全量,正是掩盖「status:"pending" 恒空」的病根;镜像后 DRAFT/ACTIVE 并发两查可演真。
  http.get("/api/trade-plans", ({ request }) => {
    const params = new URL(request.url).searchParams;
    const status = params.get("status");
    const limit = Math.max(1, Number(params.get("limit")) || t.tradePlansFixture.limit);
    const offset = Math.max(0, Number(params.get("offset")) || 0);
    const allRows = status ? t.tradePlansFixture.rows.filter((plan) => plan.status === status.toUpperCase()) : t.tradePlansFixture.rows;
    return HttpResponse.json({ rows: allRows.slice(offset, offset + limit), total: allRows.length, limit, offset });
  }),
  http.get("/api/watchlist", () => HttpResponse.json(watchlistItems)),
  http.post("/api/watchlist", async ({ request }) => {
    const body = (await request.json()) as { ts_code: string; stock_name?: string; source?: string };
    const existing = watchlistItems.find((item) => item.ts_code === body.ts_code);
    if (existing) return HttpResponse.json(existing);
    const row = {
      id: Math.max(0, ...watchlistItems.map((item) => Number(item.id) || 0)) + 1,
      ts_code: body.ts_code,
      stock_name: body.stock_name ?? null,
      stage: "CANDIDATE",
      source: body.source ?? "MANUAL",
      created_at: "2026-07-18T09:30:00+08:00",
    };
    watchlistItems = [...watchlistItems, row];
    return HttpResponse.json(row);
  }),
  http.delete("/api/watchlist/:tsCode", ({ params }) => {
    const code = decodeURIComponent(String(params.tsCode));
    const removed = watchlistItems.find((item) => item.ts_code === code) ?? { ts_code: code, status: "REMOVED" };
    watchlistItems = watchlistItems.filter((item) => item.ts_code !== code);
    return HttpResponse.json({ ...removed, status: "REMOVED" });
  }),
  // FE-1(K-1):批量入池——镜像幂等语义:已在池(watchlistFixture 现有 ts_code)→ skipped,其余 created。
  // FE-2(K-1):归档/改 note(返回补丁后的行;stage 流转服务端专有,mock 仅回显)。
  http.patch("/api/watchlist/:id", async ({ params, request }) => {
    const body = (await request.json()) as { stage?: string; note?: string };
    const found = watchlistItems.find((w) => String(w.id) === String(params.id));
    return HttpResponse.json({ ...(found ?? { id: Number(params.id), ts_code: "000000.SZ" }), ...body });
  }),
  http.post("/api/watchlist/batch", async ({ request }) => {
    const body = (await request.json()) as { items?: Array<{ ts_code: string }> };
    const inPool = new Set(watchlistItems.map((w) => w.ts_code));
    const items = body.items ?? [];
    const skipped = items.filter((i) => inPool.has(i.ts_code)).map((i) => ({ ts_code: i.ts_code, reason: "已在池" }));
    return HttpResponse.json({ created: items.length - skipped.length, skipped });
  }),
  http.get("/api/news/holdings", () => HttpResponse.json(t.holdingsNewsFixture)),
  // FE-7 P1(K-5):match_method=targeted_fetch → 定向流(链接通道过滤·响应仍为 article 行);无参照旧。
  http.get("/api/news", ({ request }) =>
    HttpResponse.json(new URL(request.url).searchParams.get("match_method") === "targeted_fetch" ? t.targetedNewsFixture : t.newsFixture),
  ),
  http.get("/api/market/industry-fund-flow", () => HttpResponse.json(t.industryFundFlowFixture)),
  http.get("/api/quote/realtime", ({ request }) => {
    // QuoteCenter(FE-HANDOFF-030 后)发 `ts_codes`;mock 同读、兼容旧 `codes`,否则指数/盯盘拿不到行情。
    const sp = new URL(request.url).searchParams;
    const codes = (sp.get("ts_codes") ?? sp.get("codes") ?? "").split(",").filter(Boolean);
    return HttpResponse.json(t.realtimeForCodes(codes.length ? codes : ["600519.SH"]));
  }),

  // 个股页
  http.get("/api/quote/intraday/:code", () => HttpResponse.json(s.intradayFixture)),
  http.get("/api/stocks/:code/daily-quotes", () => HttpResponse.json(s.dailyFixture)),
  // FE-CONSUME-001 b:批量日线(自选 spark 一次拉)。
  http.get("/api/market/daily-quotes/batch", () => HttpResponse.json(t.dailyQuotesBatchFixture)),
  http.get("/api/analytics/stocks/:code/risk-score", () => HttpResponse.json(s.riskScoreFixture)),
  http.get("/api/analytics/stocks/:code/valuation-verdict", () => HttpResponse.json(s.valuationVerdictFixture)),
  http.get("/api/analytics/stocks/:code/valuation-percentile", () => HttpResponse.json(s.valuationPercentileFixture)),
  // FE-CONSUME-001 c:组合估值分位。
  http.get("/api/analytics/portfolio/valuation-percentile", () => HttpResponse.json(t.portfolioValuationPercentileFixture)),
  http.get("/api/analytics/stocks/:code/financial-trends", () => HttpResponse.json(s.financialTrendsFixture)),
  // FE-5(K-4):产业链映射(仅 ACTIVE·投影 stats 带 horizon·evidence 四 kind)。
  http.get("/api/analytics/stocks/:code/chain-mappings", () => HttpResponse.json(s.chainMappingsFixture)),
  http.get("/api/analytics/stocks/:code/factors", () => HttpResponse.json(s.factorSnapshotFixture)),
  http.get("/api/quote/fund-flow/:code", () => HttpResponse.json(s.fundFlowFixture)),
  http.get("/api/analytics/stocks/:code/announcement-insights", () => HttpResponse.json(s.announcementInsightsFixture)),
  http.get("/api/analytics/stocks/:code/industry-comparison", () => HttpResponse.json(s.industryComparisonFixture)),
  http.get("/api/research/stocks/:code/signals", () => HttpResponse.json(s.researchSignalsFixture)),
  http.get("/api/stocks/:code", () => HttpResponse.json(s.stockInfoFixture)),
  http.get("/api/technical/:code/signals", () => HttpResponse.json(t.technicalSignalsFixture)),
  http.get("/api/analytics/market/breadth", () => HttpResponse.json(t.marketBreadthFixture)),
  http.get("/api/market/dragon-tiger", () => HttpResponse.json(s.dragonTigerFixture)),
  // K-8:同参 single-flight 可复用既有 task,成功形不变且 dispatch=null;消费者必须直取 task.id。
  http.post("/api/stocks/:code/analyze/async", () => HttpResponse.json(asyncTasks.stockAnalysisDispatchFixture)),
  http.get("/api/events/by-stock/:code", () => HttpResponse.json(s.eventsByStockFixture)),
  http.post("/api/llm/chat", () => HttpResponse.json(s.llmChatFixture)),

  // 市场页(P2-3):热度榜 / 概念扩散 / 事件链(待 CONTRACT-SYNC 校准)
  http.get("/api/hot/stocks", () => HttpResponse.json(m.hotStocksFixture)),
  http.get("/api/hot/concepts", () => HttpResponse.json(m.hotConceptsFixture)),
  http.get("/api/events/chains", () => HttpResponse.json(m.eventChainsFixture)),
  http.get("/api/macro/event-probabilities", () => HttpResponse.json(t.macroEventProbabilitiesFixture)),

  // 决策中心(P2-4):日志 / 预警 / 行为偏差 / 影子账户 / 确认执行(仅模拟)
  http.get("/api/decision-journal", () => HttpResponse.json(dc.decisionJournalFixture)),
  http.get("/api/alert-rules", ({ request }) => {
    const params = new URL(request.url).searchParams;
    const limit = Math.min(500, Math.max(1, Number(params.get("limit")) || 50));
    const offset = Math.max(0, Number(params.get("offset")) || 0);
    return HttpResponse.json({
      rows: alertRules.slice(offset, offset + limit),
      total: alertRules.length,
      limit,
      offset,
      price_basis: "INTRADAY_1M",
    });
  }),
  http.post("/api/alert-rules", async ({ request }) => {
    const body = (await request.json()) as Record<string, unknown>;
    const row = {
      ...body,
      id: Math.max(0, ...alertRules.map((rule) => Number(rule.id))) + 1,
      evaluation_status: "WIRED",
      last_eval_price: null,
      last_distance_pct: null,
    };
    alertRules = [...alertRules, row as (typeof alertRules)[number]];
    return HttpResponse.json(row);
  }),
  http.patch("/api/alert-rules/:id", async ({ params, request }) => {
    const patch = (await request.json()) as Record<string, unknown>;
    const index = alertRules.findIndex((rule) => String(rule.id) === String(params.id));
    if (index < 0) return HttpResponse.json({ detail: `alert rule ${String(params.id)} not found` }, { status: 404 });
    const updated = { ...alertRules[index], ...patch };
    alertRules = alertRules.map((rule, ruleIndex) => ruleIndex === index ? updated : rule);
    return HttpResponse.json(updated);
  }),
  http.delete("/api/alert-rules/:id", ({ params }) => {
    const found = alertRules.find((rule) => String(rule.id) === String(params.id));
    if (!found) return HttpResponse.json({ detail: `alert rule ${String(params.id)} not found` }, { status: 404 });
    alertRules = alertRules.filter((rule) => String(rule.id) !== String(params.id));
    return HttpResponse.json({ ...found, status: "DELETED" });
  }),
  http.post("/api/trade-journal/analyze", async ({ request }) => {
    const body = (await request.json()) as { account_id?: unknown; persist_reviews?: boolean; file_content_base64?: unknown; file_path?: unknown };
    if (body.persist_reviews !== false && body.account_id == null) {
      return HttpResponse.json({ detail: "account_id is required when persist_reviews is true" }, { status: 422 });
    }
    if (!body.file_content_base64 && !body.file_path) {
      return HttpResponse.json({ detail: "file_path is required" }, { status: 400 });
    }
    return HttpResponse.json({ task: { id: 4, task_type: "trade_journal.analyze", status: "queued" }, dispatch: null });
  }),
  // MSW-MIRROR-R2 ③:真契约=异步 task 流(旧「直返 id」臆造掩了真 bug)。
  http.post("/api/shadow-account/analyze", async ({ request }) => {
    const body = (await request.json()) as { file_content_base64?: unknown; file_name?: unknown; import_batch_id?: unknown };
    if (!body.file_content_base64 && body.import_batch_id == null) {
      return HttpResponse.json(dc.shadowAnalyzeBadFileFixture, { status: 400 });
    }
    if (body.file_content_base64 && !body.file_name) {
      return HttpResponse.json({ detail: "file_name is required with file_content_base64" }, { status: 400 });
    }
    if (body.file_name === "too-large.csv") {
      return HttpResponse.json(dc.shadowAnalyzeTooLargeFixture, { status: 413 });
    }
    return HttpResponse.json(dc.shadowAnalyzeDispatchFixture);
  }),
  http.get("/api/shadow-account/:id", () => HttpResponse.json(dc.shadowAccountFixture)),
  // K-6 已上线(e54f0cc·红线真 HTTP 门 PASS):mock 镜像四组响应;execute:true → 400(镜像后端焊死红线)。
  // 两态:id=99 → warn(带 warn check + preview 局部 null 示范「—」),其余 → ok 全 pass。
  http.post("/api/trade-plans/:id/confirm", async ({ params, request }) => {
    const body = (await request.json()) as { execute?: boolean } | null;
    if (body?.execute === true) return HttpResponse.json({ detail: "execute 不被支持:本终端仅模拟,绝不真实下单" }, { status: 400 });
    return HttpResponse.json(String(params.id) === "99" ? dc.confirmSimulateWarnFixture : dc.confirmSimulateOkFixture);
  }),
  // K-6 第二步(写流程终态):「写入决策日志」= PATCH finalize 已有 plan(confirm 纯读零写)。
  // mock 镜像收参:委托价列名 = plan_price(≠confirm 的 price)——缺 plan_price 键 → 422,
  // 别用宽 mock 掩盖字段名坑(urlbug 两次教训);合法则返更新后 plan(fixture 行 merge)。
  // FE-F101 ①采纳建卡:mock 镜像后端 TradePlanCreate 必填(ts_code/direction/source_report_id·
  // pydantic 缺必填=422·direction 白名单);引用/置信由后端自 report 继承——mock 同语义回填,前端不传。
  http.post("/api/trade-plans", async ({ request }) => {
    const body = (await request.json()) as Record<string, unknown> | null;
    if (!body?.ts_code || !body?.direction || body?.source_report_id == null) {
      return HttpResponse.json({ detail: "ts_code/direction/source_report_id 必填" }, { status: 422 });
    }
    if (!/^(BUY|SELL|ADD|REDUCE)$/i.test(String(body.direction))) {
      return HttpResponse.json({ detail: "direction 必须为 BUY|SELL|ADD|REDUCE" }, { status: 422 });
    }
    const base = t.tradePlansFixture.rows[0];
    return HttpResponse.json({
      ...base,
      id: 7101,
      ts_code: body.ts_code,
      direction: String(body.direction).toUpperCase(),
      status: "DRAFT",
      source_report_id: body.source_report_id,
      plan_price: body.plan_price ?? null,
      position_pct: body.position_pct ?? null,
      stop_loss_price: body.stop_loss_price ?? null,
      take_profit_price: body.take_profit_price ?? null,
      rationale: body.rationale ?? null,
      // 镜像后端继承语义:citations/confidence 来自 report(非请求体)。
      confidence: 0.78,
    });
  }),
  // K-23 成交回填:trade 340 模拟 40/100→QUEUED，trade 360 再补 60→FILLED；重复同 ID 幂等返同累计值。
  http.post("/api/trade-plans/:id/link-trade", async ({ params, request }) => {
    const body = (await request.json()) as { trade_id?: unknown } | null;
    if (body?.trade_id == null || !Number.isInteger(Number(body.trade_id))) {
      return HttpResponse.json({ detail: "trade_id 必填(整数)" }, { status: 422 });
    }
    const found = t.tradePlansFixture.rows.find((p) => String(p.id) === String(params.id));
    const complete = body.trade_id === 360;
    return HttpResponse.json({
      ...(found ?? t.tradePlansFixture.rows[0]),
      id: Number(params.id),
      status: complete ? "FILLED" : "QUEUED",
      filled_shares: complete ? 100 : 40,
      fill_count: complete ? 2 : 1,
      filled_price: complete ? 1715 : 1712.5,
      realized_pnl: complete ? 1250 : 0,
      simulated_pnl: null,
      simulated_return_ratio: null,
    });
  }),
  http.patch("/api/trade-plans/:id", async ({ params, request }) => {
    const body = (await request.json()) as Record<string, unknown> | null;
    if (!body || !("plan_price" in body)) {
      return HttpResponse.json({ detail: "委托价字段名为 plan_price(confirm 的 price 在此无效)" }, { status: 422 });
    }
    const found = t.tradePlansFixture.rows.find((p) => String(p.id) === String(params.id));
    return HttpResponse.json({ ...(found ?? { id: Number(params.id) }), ...body });
  }),

  // 组合(P2-5 批 A):账户 / 持仓 / 成交流水 / 资金流水 / 复盘 / 补录(手动流水)
  http.get("/api/investment-accounts", () => HttpResponse.json(pf.investmentAccountsFixture)),
  // FE-F102 ①:新建账户(AccountCreate 必填 account_name·缺→422 镜像 pydantic;返新账户行形同列表)。
  http.post("/api/investment-accounts", async ({ request }) => {
    const body = (await request.json()) as Record<string, unknown> | null;
    if (!body?.account_name || String(body.account_name).trim() === "") {
      return HttpResponse.json({ detail: "account_name 必填" }, { status: 422 });
    }
    return HttpResponse.json({ id: 9001, account_name: body.account_name, broker_name: body.broker_name ?? "未设置券商", cash_balance: 0, total_assets: 0 });
  }),
  // FE-F102 ②:记资金流水(CashFlowCreate 必填 flow_type/flow_date/amount·缺→422)。
  http.post("/api/investment-accounts/:accountId/cash-flows", async ({ params, request }) => {
    const body = (await request.json()) as Record<string, unknown> | null;
    if (!body?.flow_type || !body?.flow_date || body?.amount == null) {
      return HttpResponse.json({ detail: "flow_type/flow_date/amount 必填" }, { status: 422 });
    }
    return HttpResponse.json({ id: 9101, account_id: Number(params.accountId), ...body, currency: "CNY", source: "MANUAL", status: "confirmed" });
  }),
  http.get("/api/investment-accounts/positions", () => HttpResponse.json(pf.positionsFixture)),
  http.get("/api/investment-accounts/trades", () => HttpResponse.json(pf.ledgerFixture)),
  http.get("/api/investment-accounts/cash-flows", () => HttpResponse.json(pf.cashFlowsFixture)),
  http.get("/api/investment-accounts/reviews", ({ request }) => {
    const params = new URL(request.url).searchParams;
    if (params.get("paginated") !== "true" || params.get("limit") !== "50" || !params.get("account_id")) {
      return HttpResponse.json({ detail: "paginated=true, limit=50 and account_id are required" }, { status: 422 });
    }
    if (params.has("cursor")) {
      return HttpResponse.json({ detail: "invalid review cursor" }, { status: 400 });
    }
    return HttpResponse.json(pf.reviewsFixture);
  }),
  // FE-HANDOFF-041 ①+R2:mock 镜像真 route(路径段 account_id)+ 真收参(canonical side,缺/非法 → 422)。
  // 两次教训:宽 mock 掩盖过 405(URL 错)与 422(payload 错)——mock 必须连行为一起镜像。
  http.post("/api/investment-accounts/:accountId/trades", async ({ request }) => {
    const body = (await request.json()) as { side?: string; fee?: unknown; tax?: unknown } | null;
    if (body?.side !== "BUY" && body?.side !== "SELL") {
      return HttpResponse.json({ detail: "side 必须为 canonical BUY/SELL" }, { status: 422 });
    }
    if ([body.fee, body.tax].some((value) => value !== undefined && (typeof value !== "number" || value < 0))) {
      return HttpResponse.json({ detail: "fee/tax 必须为非负数" }, { status: 422 });
    }
    return HttpResponse.json({ ok: true, recorded: true, fee: body.fee ?? 0, tax: body.tax ?? 0 });
  }),
  // 组合批 B(分析视图):行业暴露 / 对标 / 回测 / 风险快照 / 归因(risk-exposure) / 调仓
  http.get("/api/analytics/portfolio/industry-exposure", () => HttpResponse.json(pf.industryExposureFixture)),
  http.get("/api/analytics/portfolio/benchmark", () => HttpResponse.json(pf.portfolioBenchmarkFixture)),
  http.get("/api/analytics/portfolio/backtest", () => HttpResponse.json(pf.portfolioBacktestFixture)),
  http.get("/api/analytics/portfolio/risk-snapshot", () => HttpResponse.json(pf.riskSnapshotFixture)),
  http.get("/api/analytics/portfolio/risk-exposure", () => HttpResponse.json(pf.riskExposureFixture)),
  http.get("/api/analytics/portfolio/attribution", () => HttpResponse.json(pf.attributionFixture)),
  http.get("/api/analytics/portfolio/rebalance", () => HttpResponse.json(pf.rebalanceFixture)),

  // 研究中心(P2-6 批 A):研报库 / 建议追踪 / 研究运行
  http.get("/api/reports", ({ request }) => {
    const params = new URL(request.url).searchParams;
    if (params.get("include_first_detail") !== "true") return HttpResponse.json(lab.reportsListFixture);
    const tsCode = params.get("ts_code");
    const reportType = params.get("report_type");
    const limit = Math.max(1, Number(params.get("limit")) || 50);
    const rows = lab.reportsWithFirstDetailFixture
      .filter((row) => !tsCode || row.subject_ts_code === tsCode)
      .filter((row) => !reportType || row.report_type === reportType)
      .slice(0, limit);
    return HttpResponse.json(rows);
  }),
  http.get("/api/reports/premarket/latest", () => HttpResponse.json(fx.premarketBriefFixture)),
  http.get("/api/reports/:id", ({ params }) =>
    HttpResponse.json(String(params.id) === "2" ? fx.reportRetractedFixture : fx.reportDetailFixture),
  ),
  http.get("/api/recommendations", () => HttpResponse.json(lab.recsListFixture)),
  http.get("/api/recommendations/stats", () => HttpResponse.json(lab.recommendationStatsFixture)),
  http.post("/api/recommendations/evaluate", () => HttpResponse.json({ evaluated_count: 4, results: [] })),
  http.get("/api/tasks", () => HttpResponse.json(lab.researchTasksFixture)),
  // FE-FIX-002:bench task 轮询;MSW-MIRROR-R2 ③:shadow task(id=5001)分流两拍(第一拍 running、第二拍起 succeeded)——证 UI 真走 pending→结果态。
  http.get("/api/tasks/:id", ({ params }) => {
    if (String(params.id) === "4") {
      biasTaskPolls += 1;
      return HttpResponse.json(biasTaskPolls <= 1 ? dc.biasTaskRunningFixture : dc.biasTaskDoneFixture);
    }
    if (String(params.id) === "5001") {
      shadowTaskPolls += 1;
      return HttpResponse.json(shadowTaskPolls <= 1 ? dc.shadowTaskRunningFixture : dc.shadowTaskDoneFixture);
    }
    if (String(params.id) === "5050") {
      coverageTaskPolls += 1;
      return HttpResponse.json(coverageTaskPolls <= 1 ? ops.coverageRefreshTaskRunningFixture : ops.coverageRefreshTaskDoneFixture);
    }
    if (String(params.id) === "5101") return HttpResponse.json(asyncTasks.stockAnalysisTaskDoneFixture);
    if (String(params.id) === "5151") return HttpResponse.json(asyncTasks.catchUpTaskDoneFixture);
    if (String(params.id) === "6201") {
      backtestTaskPolls += 1;
      return HttpResponse.json(backtestTaskPolls <= 1 ? lab.backtestTaskRunningFixture : lab.backtestTaskDoneFixture);
    }
    if (String(params.id) === "premarket-20260717") return HttpResponse.json(lab.premarketTaskResultFixture);
    if (String(params.id) === "event-report-20260717") return HttpResponse.json(lab.eventReportTaskResultFixture);
    return HttpResponse.json(lab.benchTaskResultFixture);
  }),
  // 发起研判走 /stocks/:code/analyze/async(已 mock,见个股页);POST /tasks 已弃(033)。

  // 研究中心(P2-6 批 B):结论 / 就绪 / 因子 Alpha Zoo / 回测三重验证 / 市场状态 regime
  http.get("/api/analytics/research/factor-conclusions", () => HttpResponse.json(lab.factorConclusionsFixture)),
  http.get("/api/analytics/research/event-conclusions", () => HttpResponse.json(lab.eventConclusionsFixture)),
  http.get("/api/analytics/report-readiness/scan", () => HttpResponse.json(lab.readinessFixture)),
  http.post("/api/analytics/report-readiness/repair", () => HttpResponse.json(lab.readinessFixture)),
  http.get("/api/quant/factors", () => HttpResponse.json(lab.quantFactorsFixture)),
  http.post("/api/quant/factors/bench", () => HttpResponse.json(lab.benchDispatchFixture)),
  http.post("/api/reports/premarket/generate/async", () => HttpResponse.json(lab.premarketDispatchFixture)),
  http.post("/api/workflows/event-driven-report/async", () => HttpResponse.json(lab.eventReportDispatchFixture)),
  http.post("/api/quant/backtest/runs", async ({ request }) => {
    const body = (await request.json()) as { strategy?: unknown; ts_codes?: unknown };
    if (body.strategy !== "ma_cross_long_only" || !Array.isArray(body.ts_codes) || body.ts_codes.length === 0) {
      return HttpResponse.json({ detail: "strategy and ts_codes are required" }, { status: 422 });
    }
    return HttpResponse.json(lab.backtestDispatchFixture);
  }),
  // FE-CONSUME-001 a:回测历史列表(GET·仅 completed)——注册在 :id 前,避免歧义。
  http.get("/api/quant/backtest/runs", () => HttpResponse.json(lab.backtestRunsListFixture)),
  http.get("/api/quant/backtest/runs/:id", () => HttpResponse.json(lab.backtestRunFixture)),
  http.get("/api/analytics/market/regime", () => HttpResponse.json(lab.regimeFixture)),

  // 发现(P2-7):智能选股 / 主题赛道 / 自选分组
  http.get("/api/iwencai/query", () => HttpResponse.json(dsc.screenerResponseFixture)),
  http.get("/api/themes", () => HttpResponse.json(themes.filter((theme) => theme.status !== "ARCHIVED" && theme.kind !== "AUTO"))),
  http.get("/api/admin/themes/auto-candidates", ({ request }) => {
    const params = new URL(request.url).searchParams;
    const status = params.get("status") ?? "ACTIVE";
    const limit = Math.min(100, Math.max(1, Number(params.get("limit")) || 50));
    const offset = Math.max(0, Number(params.get("offset")) || 0);
    const rows = autoThemeCandidates.filter((theme) => theme.kind === "AUTO" && theme.status === status);
    return HttpResponse.json({ rows: rows.slice(offset, offset + limit), total: rows.length, limit, offset });
  }),
  http.post("/api/themes", async ({ request }) => {
    const body = (await request.json()) as Record<string, unknown>;
    if (!body.name) return HttpResponse.json({ detail: "name 必填" }, { status: 422 });
    const row = { ...body, id: Math.max(0, ...themes.map((theme) => Number(theme.id))) + 1, slug: null, member_count: 0, avg_pct_chg: null };
    themes = [...themes, row];
    return HttpResponse.json(row);
  }),
  http.patch("/api/themes/:id", async ({ params, request }) => {
    const patch = (await request.json()) as Record<string, unknown>;
    const found = themes.find((theme) => String(theme.id) === String(params.id));
    if (!found) return HttpResponse.json({ detail: "theme not found" }, { status: 404 });
    const updated = { ...found, ...patch };
    themes = themes.map((theme) => String(theme.id) === String(params.id) ? updated : theme);
    return HttpResponse.json(updated);
  }),
  http.delete("/api/themes/:id", ({ params }) => {
    const found = themes.find((theme) => String(theme.id) === String(params.id));
    if (!found) return HttpResponse.json({ detail: "theme not found" }, { status: 404 });
    const archived = { ...found, status: "ARCHIVED" };
    themes = themes.map((theme) => String(theme.id) === String(params.id) ? archived : theme);
    return HttpResponse.json(archived);
  }),
  http.post("/api/admin/themes/:id/adopt", ({ params }) => {
    const found = autoThemeCandidates.find((theme) => String(theme.id) === String(params.id) && theme.kind === "AUTO" && theme.status === "ACTIVE");
    if (!found) return HttpResponse.json({ detail: "theme not found" }, { status: 404 });
    const adopted = { ...found, kind: "SYSTEM", status: "ACTIVE" };
    autoThemeCandidates = autoThemeCandidates.filter((theme) => String(theme.id) !== String(params.id));
    themes = [...themes.filter((theme) => String(theme.id) !== String(params.id)), adopted];
    return HttpResponse.json(adopted);
  }),
  http.post("/api/admin/themes/:id/reject", ({ params }) => {
    const found = autoThemeCandidates.find((theme) => String(theme.id) === String(params.id) && theme.kind === "AUTO" && theme.status === "ACTIVE");
    if (!found) return HttpResponse.json({ detail: "theme not found" }, { status: 404 });
    const rejected = { ...found, status: "ARCHIVED" };
    autoThemeCandidates = autoThemeCandidates.map((theme) => String(theme.id) === String(params.id) ? rejected : theme);
    return HttpResponse.json(rejected);
  }),
  // 主题成分增删镜像真 route；删除返 RemovedResult，不伪装 ThemeMember。
  http.get("/api/themes/:id/members", ({ params }) => HttpResponse.json(themeMembers.filter((member) => String(member.theme_id) === String(params.id)))),
  http.post("/api/themes/:id/members", async ({ params, request }) => {
    const body = (await request.json()) as Record<string, unknown>;
    if (!body.ts_code) return HttpResponse.json({ detail: "ts_code 必填" }, { status: 422 });
    const row = { ...body, id: Math.max(0, ...themeMembers.map((member) => Number(member.id))) + 1, theme_id: Number(params.id) };
    themeMembers = [...themeMembers.filter((member) => !(String(member.theme_id) === String(params.id) && member.ts_code === body.ts_code)), row];
    return HttpResponse.json(row);
  }),
  http.delete("/api/themes/:id/members/:tsCode", ({ params }) => {
    const before = themeMembers.length;
    themeMembers = themeMembers.filter((member) => !(String(member.theme_id) === String(params.id) && String(member.ts_code) === String(params.tsCode)));
    return HttpResponse.json({ removed: before - themeMembers.length });
  }),
  http.get("/api/watchlist-groups", () => HttpResponse.json(watchlistGroups.filter((group) => group.status !== "ARCHIVED"))),
  http.post("/api/watchlist-groups", async ({ request }) => {
    const body = (await request.json()) as Record<string, unknown>;
    if (!body.name) return HttpResponse.json({ detail: "name 必填" }, { status: 422 });
    const row = { ...body, id: Math.max(0, ...watchlistGroups.map((group) => Number(group.id))) + 1 };
    watchlistGroups = [...watchlistGroups, row];
    return HttpResponse.json(row);
  }),
  http.patch("/api/watchlist-groups/:id", async ({ params, request }) => {
    const patch = (await request.json()) as Record<string, unknown>;
    const found = watchlistGroups.find((group) => String(group.id) === String(params.id));
    if (!found) return HttpResponse.json({ detail: "watchlist group not found" }, { status: 404 });
    const updated = { ...found, ...patch };
    watchlistGroups = watchlistGroups.map((group) => String(group.id) === String(params.id) ? updated : group);
    return HttpResponse.json(updated);
  }),
  http.delete("/api/watchlist-groups/:id", ({ params }) => {
    const found = watchlistGroups.find((group) => String(group.id) === String(params.id));
    if (!found) return HttpResponse.json({ detail: "watchlist group not found" }, { status: 404 });
    const archived = { ...found, status: "ARCHIVED" };
    watchlistGroups = watchlistGroups.map((group) => String(group.id) === String(params.id) ? archived : group);
    return HttpResponse.json(archived);
  }),

  // 运维(P2-8 批 A):健康 / 数据源 / 同步 / 调度(admin-only)
  http.get("/api/admin/ops/dashboard", () => HttpResponse.json(ops.opsDashboardFixture)),
  http.get("/api/admin/data-sources/health", () => HttpResponse.json(ops.dataSourcesFixture)),
  http.get("/api/admin/data-sync/strategy", () => HttpResponse.json(ops.dataSyncStrategyFixture)),
  http.get("/api/admin/data-sync/coverage-snapshot", () => HttpResponse.json(ops.dataSyncCoverageFixture)),
  http.post("/api/admin/data-sync/coverage-snapshot/async", () => HttpResponse.json(ops.coverageRefreshDispatchFixture)),
  http.get("/api/scheduler/status", () => HttpResponse.json(ops.schedulerStatusFixture)),
  http.get("/api/scheduler/runs", () => HttpResponse.json(ops.schedulerRunsFixture)),
  // 运维批 B:通知 / 标的 / 审计
  http.get("/api/notifications/channels", () => HttpResponse.json(ops.notificationChannelsFixture)),
  http.get("/api/notifications/logs", () => HttpResponse.json(ops.notificationHistoryFixture)),
  http.post("/api/notifications/test", () => HttpResponse.json(ops.notificationTestFixture)),
  http.get("/api/instruments", () => HttpResponse.json(ops.instrumentsFixture)),
  http.get("/api/instruments/types", () => HttpResponse.json(ops.instrumentTypesFixture)),
  http.get("/api/admin/audit-logs", () => HttpResponse.json(ops.auditLogsFixture)),
  // 批9:LLM 调用审计 / 数据同步写动作 / 调度启停 / 设置(profiles/tushare/sessions)
  http.get("/api/llm/calls", () => HttpResponse.json(ops.llmCallsFixture)),
  http.post("/api/admin/data-sync/catch-up/async", () => HttpResponse.json(asyncTasks.catchUpDispatchFixture)),
  http.put("/api/scheduler/jobs/:name/toggle", () => HttpResponse.json({ ok: true })),
  http.get("/api/config/llm/providers", () => HttpResponse.json(ops.llmProviderRegistryFixture)),
  http.get("/api/config/llm/profiles", () => HttpResponse.json(llmProfiles)),
  http.post("/api/config/llm/profiles", async ({ request }) => {
    const body = await request.json() as Record<string, unknown>;
    const id = Math.max(0, ...llmProfiles.map((profile) => Number(profile.id))) + 1;
    const official = ops.llmProviderRegistryFixture[String(body.provider) as keyof typeof ops.llmProviderRegistryFixture];
    const row = {
      id, user_id: 1, name: body.name, provider: body.provider, provider_kind: body.provider_kind,
      base_url: body.provider_kind === "OFFICIAL" ? official?.base_url ?? "" : body.base_url,
      model: body.model, enabled: body.enabled, is_default: llmProfiles.length === 0 || body.is_default === true,
      timeout_seconds: body.timeout_seconds, max_retries: body.max_retries, tested_at: null, test_status: null, test_error: null,
      has_api_key: true, api_key_mask: "已配置 · 末四位 7A9C", created_at: "2026-07-19T10:00:00+08:00", updated_at: "2026-07-19T10:00:00+08:00",
      secret_version: 1, metadata: {},
    };
    if (row.is_default) llmProfiles = llmProfiles.map((profile) => ({ ...profile, is_default: false }));
    llmProfiles = [row, ...llmProfiles];
    return HttpResponse.json(row);
  }),
  http.put("/api/config/llm/profiles/:id", async ({ params, request }) => {
    const body = await request.json() as Record<string, unknown>;
    const current = llmProfiles.find((profile) => String(profile.id) === String(params.id));
    if (!current) return HttpResponse.json({ detail: "llm profile not found" }, { status: 404 });
    const official = ops.llmProviderRegistryFixture[String(body.provider) as keyof typeof ops.llmProviderRegistryFixture];
    const row: Record<string, unknown> = { ...current, ...body, base_url: body.provider_kind === "OFFICIAL" ? official?.base_url ?? "" : body.base_url, updated_at: "2026-07-19T10:05:00+08:00" };
    delete row.api_key;
    delete row.confirm;
    if (body.is_default === true) llmProfiles = llmProfiles.map((profile) => ({ ...profile, is_default: false }));
    llmProfiles = llmProfiles.map((profile) => String(profile.id) === String(params.id) ? row : profile);
    return HttpResponse.json(row);
  }),
  http.post("/api/config/llm/profiles/:id/default", ({ params }) => {
    let selected: Record<string, unknown> | undefined;
    llmProfiles = llmProfiles.map((profile) => {
      const row = { ...profile, is_default: String(profile.id) === String(params.id) };
      if (row.is_default) selected = row;
      return row;
    });
    return selected ? HttpResponse.json(selected) : HttpResponse.json({ detail: "llm profile not found" }, { status: 404 });
  }),
  http.post("/api/config/llm/profiles/:id/test", ({ params }) => {
    const current = llmProfiles.find((profile) => String(profile.id) === String(params.id));
    if (!current) return HttpResponse.json({ detail: "llm profile not found" }, { status: 404 });
    const profile: Record<string, unknown> = { ...current, tested_at: "2026-07-19T10:10:00+08:00", test_status: "OK", test_error: null };
    llmProfiles = llmProfiles.map((row) => String(row.id) === String(params.id) ? profile : row);
    return HttpResponse.json({ profile, ok: true, provider: profile.provider, model: profile.model, latency_ms: 320 });
  }),
  http.delete("/api/config/llm/profiles/:id", ({ params, request }) => {
    const url = new URL(request.url);
    const current = llmProfiles.find((profile) => String(profile.id) === String(params.id));
    if (!current) return HttpResponse.json({ detail: "llm profile not found" }, { status: 404 });
    if (url.searchParams.get("confirm") !== "true" || url.searchParams.get("confirm_text") !== current.name) {
      return HttpResponse.json({ detail: "explicit confirmation required" }, { status: 400 });
    }
    llmProfiles = llmProfiles.filter((profile) => String(profile.id) !== String(params.id));
    return HttpResponse.json({ ok: true });
  }),
  http.get("/api/config/system/tushare", () => HttpResponse.json(ops.tushareConfigFixture)),
  http.get("/api/auth/sessions", () => HttpResponse.json(ops.authSessionsFixture)),

  // 其余契约端点
  http.get("/api/analytics/portfolio/valuation", () => HttpResponse.json(fx.portfolioValuationFixture)),
  http.get("/api/stocks/:code/financial-indicators", () => HttpResponse.json([fx.financialIndicatorFixture])),
];
