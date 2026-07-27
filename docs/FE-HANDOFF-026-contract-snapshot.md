# FE-HANDOFF-026 契约快照:前端消费端点全表 + 16 zod 字段级 shape

> 配 `FRONTEND_BACKEND_HANDOFF.md` 的 FE-HANDOFF-026。后端 DM-3 `response_model` 的**逐字段对齐源**。
> 时点快照(2026-06-23,FE-REFACTOR/P4 冻结态)。真相源仍是 `web/src/api/types/*.ts` + `web/src/api/schemas/` + `*Hooks.ts`;本表为便于后端不 reverse-engineer 的镜像。
> 模板参数统一写 `{param}`。约 130 个唯一 `METHOD path`。

## zod 记号 → pydantic 对照
- `.nullish()` = 可空且可缺 → `Optional[X] = None`(响应里可不带键或为 null)
- `.nullable()` = 可空(`X | None`);`.optional()` = 可缺键
- `.coerce.*` = 前端会强转类型;后端应直接给正确标量,别依赖前端转
- `.catch(默认)` = 解析失败/缺失时前端回退该默认值 → **后端应保证该字段在**,否则前端静默用默认
- `.passthrough()` = 允许额外键 → 后端可加字段不破前端
- `.default(null)` = 缺省 null

---

## Part A — 消费端点全表(`METHOD path → Type`)

### /auth
```
GET    /auth/status                              → AuthStatus
GET    /auth/me                                  → AuthUser
POST   /auth/login                               → { user: AuthUser }
POST   /auth/logout                              → { ok: boolean }
POST   /auth/register                            → AuthUser
POST   /auth/bootstrap-admin                     → AuthUser
GET    /auth/sessions                            → AuthSessionRow[]
DELETE /auth/sessions/{session_id}?confirm=true  → AuthSessionRow
GET    /auth/tokens                              → ApiTokenRow[]
POST   /auth/tokens                              → ApiTokenRow
DELETE /auth/tokens/{token_id}?confirm=true      → ApiTokenRow
POST   /auth/password-reset/consume              → { user_id: number }
```

### /admin
```
GET    /admin/users                              → AuthUser[]
PUT    /admin/users/{user_id}/status             → AuthUser
GET    /admin/invites                            → InviteRow[]
POST   /admin/invites                            → InviteRow
DELETE /admin/invites/{invite_id}                → InviteRow
POST   /admin/password-resets                    → PasswordResetCodeRow
GET    /admin/audit-logs                         → AuditLogRow[]
GET    /admin/ops/dashboard                      → OpsDashboard
GET    /admin/object-assets                      → ObjectAssetsResponse
GET    /admin/news-object-refs                   → NewsObjectRefsResponse
GET    /admin/object-access-audits               → ObjectAccessAuditsResponse
GET    /admin/news/governance-audit              → NewsGovernanceAudit
POST   /admin/news/ingest-batches/{batch_id}/replay → NewsIngestReplayResult
POST   /admin/positions/repair-names             → { fixed_count, fixed: {id,ts_code,name}[] }
GET    /admin/data-sources/health                → DataSourceHealthResponse
POST   /admin/data-sources/health                → DataSourceHealthResponse
GET    /admin/data-sync/strategy                 → DataSyncStrategyResponse
GET    /admin/data-sync/coverage-snapshot        → DataSyncCoverageSnapshot
POST   /admin/data-sync/coverage-snapshot/async  → TaskRunEnqueueResponse
GET    /admin/data-sync/catch-up-plan            → DataSyncCatchupPlan
POST   /admin/data-sync/catch-up/async           → DataSyncCatchupResponse
PUT    /admin/config/system/tushare              → TushareSystemConfig
POST   /admin/config/system/tushare/test         → { ok, error?, sample_size? }
DELETE(候选) GET /admin/timescale/market-signals/coverage、POST /admin/timescale/market-signals/backfill、POST /admin/mappings/reload  (见③删候选)
```

### /analytics
```
GET    /analytics/portfolio/overview                  → PortfolioOverview
GET    /analytics/portfolio/risk-exposure             → PortfolioRiskExposure
GET    /analytics/portfolio/risk-snapshot             → PortfolioRiskSnapshot
GET    /analytics/portfolio/position-suggestions      → PositionSuggestionResponse
GET    /analytics/portfolio/valuation                 → [zod] 见 Part B
GET    /analytics/stocks/{ts_code}/risk-score              → StockRiskScore
GET    /analytics/stocks/{ts_code}/valuation-percentile    → ValuationPercentile
GET    /analytics/stocks/{ts_code}/industry-comparison     → IndustryComparison
GET    /analytics/stocks/{ts_code}/valuation-verdict       → ValuationVerdict
GET    /analytics/stocks/{ts_code}/eps-forecast            → EpsForecastResponse
GET    /analytics/stocks/{ts_code}/concept-attribution     → ConceptAttributionResponse
GET    /analytics/stocks/{ts_code}/factors                 → FactorSnapshot
GET    /analytics/stocks/{ts_code}/data-quality            → StockDataQuality
GET    /analytics/stocks/{ts_code}/announcement-insights   → AnnouncementInsightRow[]
GET    /analytics/events/factor-stats                  → EventFactorStats
GET    /analytics/market/regime                        → MarketRegime
GET    /analytics/research/factor-conclusions          → [zod] 见 Part B
GET    /analytics/research/event-conclusions           → [zod] 见 Part B
GET    /analytics/report-readiness/scan                → [zod] 见 Part B
POST   /analytics/report-readiness/repair              → [zod] 见 Part B
(删候选: /analytics/portfolio/attribution、/analytics/stocks/{ts_code}/research-conclusions、/report-inputs、POST .../factors/backfill-missing、/analytics/factors/catalog、/analytics/factors/validate、/analytics/trade-reviews/stats)
```

### /research /capital
```
GET    /research/list                            → ResearchItem[]
POST   /research/download/{info_code}            → { path, info_code }
GET    /research/stocks/{ts_code}/signals        → ResearchSignalsResponse
GET    /capital/stocks/{ts_code}/snapshot        → CapitalLayerSnapshot
```

### /market /quote /hot
```
GET    /market/sync-jobs                          → SyncJobRow[]
POST   /market/sync-jobs/{job_id}/cancel          → (void)
POST   /market/backfill                           → StartJobResult
POST   /market/incremental-sync                   → StartJobResult
POST   /market/reconcile-stale                    → { progress_reclaimed, jobs_reclaimed }
GET    /market/dragon-tiger                        → DragonTigerResponse
GET    /market/north-minute                        → ❌已删/历史:后端 95df686(2026-06-18)退役(假更新取证),现 404;前端纯撤卡(FE-MARKET-001),不在后端待删清单
GET    /quote/realtime                             → RealtimeQuote[]   (QuoteCenter 唯一轮询源)
GET    /quote/intraday/{ts_code}                   → IntradayQuoteResponse
GET    /quote/fund-flow/{ts_code}                  → FundFlowResult
GET    /quote/fund-flow/industry                   → { items: IndustryFundFlowItem[], fetched_at }
GET    /hot/stocks                                 → HotStocksResponse
GET    /hot/concepts                               → { items: HotConcept[], fetched_at }
GET    /hot/strong                                 → HotStocksResponse
(删候选: /market/coverage、/market/health-check、POST /market/repair、POST /market/stock-basic/sync、GET /quote/orderbook/{ts_code}、GET /quote/fund-flow/holdings/batch)
```

### /stocks /technical /fundamentals
```
POST   /stocks/{ts_code}/analyze                   → StockAnalysisResult   (两处相同定义,单一 response_model 即可)
POST   /stocks/{ts_code}/analyze/async             → TaskRunEnqueueResponse (同上)
GET    /stocks/search                              → StockSearchHit[]
GET    /stocks/{ts_code}/daily-quotes              → DailyQuoteRow[]
GET    /stocks/{ts_code}/adj-factors               → AdjFactorRow[]
GET    /stocks/{ts_code}/financial-indicators      → [zod] 见 Part B
GET    /technical/{ts_code}/signals                → TechnicalSignals
GET    /technical/{ts_code}/indicators             → TechnicalIndicators
GET    /fundamentals/{ts_code}/income              → IncomeRow[]
GET    /fundamentals/{ts_code}/balance             → BalanceRow[]
GET    /fundamentals/{ts_code}/cashflow            → CashflowRow[]
(删候选: POST /fundamentals/{income,balance,cashflow}/sync)
```

### /news /macro /events
```
GET    /news                                       → NewsRow[]
GET    /news/search                                → NewsSearchResponse
GET    /news/holdings                              → { ts_codes:string[], news:NewsRow[] }
POST   /news/sync                                  → NewsSyncResult
POST   /news/postprocess/backfill/async            → TaskRunEnqueueResponse
GET    /macro/event-probabilities                  → MacroEventProbabilitiesResponse
POST   /events/backfill-validation-history         → HistoricalBackfillResult
POST   /events/backfill-market-signals             → HistoricalBackfillResult
GET    /events/by-stock/{ts_code}                  → EventImpactRow[]
GET    /events/impacts                              → EventImpactRow[]
GET    /events/chains                               → EventChainsResponse
(删候选: GET /events  —— 注意 by-stock/impacts/chains 仍活,按 method/路径粒度)
```

### /investment-accounts
```
GET    /investment-accounts                                → InvestmentAccount[]
POST   /investment-accounts                                → InvestmentAccount
GET    /investment-accounts/overview                       → AccountOverview
GET    /investment-accounts/positions                      → AccountPosition[]
GET    /investment-accounts/trades                         → AccountTrade[]
GET    /investment-accounts/cash-flows                     → AccountCashFlow[] ⚠️另一 hook 标 CashFlowRow[](需对齐)
GET    /investment-accounts/reviews                        → AccountReview[]
GET    /investment-accounts/risk                           → PortfolioRiskExposure
GET    /investment-accounts/position-suggestions          → PositionSuggestionResponse
GET    /investment-accounts/news                           → { account_id, ts_codes, news:NewsRow[] }
POST   /investment-accounts/{account_id}/trades           → AccountTrade
POST   /investment-accounts/{account_id}/cash-flows       → AccountCashFlow ⚠️另一 hook CashFlowRow(live,保留)
POST   /investment-accounts/recalculate                  → { accounts, trades_replayed, positions_active }
(删候选: 账户导入流水线全套 —— GET /imports、/imports/{batch_id}/rows、POST /{account_id}/imports、/imports/{batch_id}/revert、/imports/{batch_id}/confirm)
```

### /research-portfolios
```
GET    /research-portfolios                                  → ResearchPortfolio[]
POST   /research-portfolios                                  → ResearchPortfolio
GET    /research-portfolios/{id}                             → ResearchPortfolio
PUT    /research-portfolios/{id}                             → ResearchPortfolio
DELETE /research-portfolios/{id}                             → { deleted, id }
POST   /research-portfolios/from-account-snapshot           → ResearchPortfolio
POST   /research-portfolios/from-position-suggestions       → ResearchPortfolio
POST   /research-portfolios/{id}/archive                    → ResearchPortfolio
PUT    /research-portfolios/{id}/positions                  → ResearchPortfolioPosition
DELETE /research-portfolios/{id}/positions/{positionId}     → { deleted, id }
GET    /research-portfolios/{id}/compare                    → ResearchPortfolioCompare
POST   /research-portfolios/{id}/backtest                   → ResearchPortfolioBacktest
GET    /research-portfolios/{id}/rebalance-draft            → ResearchPortfolioRebalanceDraft
GET    /research-portfolios/{id}/risk-budget               → ResearchPortfolioRiskBudget
GET    /research-portfolios/{id}/shares                     → ResearchPortfolioShare[]
POST   /research-portfolios/{id}/shares                     → ResearchPortfolioShare
DELETE /research-portfolios/shares/{shareId}                → { revoked, id }
GET    /research-portfolios/shared-with-me                  → SharedResearchPortfolio[]
POST   /research-portfolios/{id}/copy                       → ResearchPortfolio
POST   /research-portfolios/shares/{shareId}/copy           → ResearchPortfolio
(删候选: PUT /research-portfolios/{id}/positions/bulk)
```

### /reports /quant /recommendations /workflows /tasks
```
GET    /reports                                    → [zod] reportRow[](unwrapList) 见 Part B
GET    /reports/premarket/latest                   → [zod] reportDetail 见 Part B
GET    /reports/{report_id}                        → [zod] reportDetail 见 Part B
POST   /reports/premarket/generate/async           → TaskRunEnqueueResponse
GET    /quant/factors                              → [zod] 见 Part B
POST   /quant/factors/bench                         → TaskRunEnqueueResponse
POST   /quant/backtest/runs                          → TaskRunEnqueueResponse
GET    /quant/backtest/runs/{identifier}            → [zod] quantBacktestRunLookupSchema(见 schemas/quant.ts:嵌套 equity/montecarlo/sharpe-ci/walk-forward)
GET    /recommendations                            → [zod] 见 Part B
GET    /recommendations/stats                       → [zod] 见 Part B
POST   /recommendations/evaluate                    → [zod] 见 Part B
POST   /workflows/event-driven-report/async         → TaskRunEnqueueResponse
GET    /tasks                                       → TaskRunRow[]  ✅(POST /tasks 删,见③)
GET    /tasks/{task_id}                              → TaskRunRow
POST   /tasks/{task_id}/cancel                       → TaskRunRow
(删候选: POST /reports/premarket/generate(同步)、POST /workflows/stock-research、POST /workflows/event-driven-report(同步)、POST /tasks)
```

### /scheduler /notifications /llm /config /backup /themes /watchlist* /instruments /alert-rules /action-queue /trade-plans /decision-journal /trade-journal /iwencai /meta /health
```
GET    /scheduler/status              → SchedulerStatus
GET    /scheduler/runs               → SchedulerRun[]
POST   /scheduler/jobs/{name}/trigger → (void)
PUT    /scheduler/jobs/{name}/toggle  → (void)
POST   /scheduler/start / stop        → { running? }
GET    /notifications/channels        → NotificationChannel[]
GET    /notifications/logs            → NotificationLog[]
POST   /notifications/test            → { results: Record<string,unknown> }
POST   /notifications/send-report     → [zod] 见 Part B
GET    /llm/calls                     → LLMCall[]
POST   /llm/chat                      → LLMChatResponse
GET    /config/llm/providers          → Record<string, OfficialLLMProvider>
GET    /config/llm/profiles           → LLMProfile[]
POST   /config/llm/profiles           → LLMProfile
PUT    /config/llm/profiles/{id}      → LLMProfile
DELETE /config/llm/profiles/{id}?confirm → { ok }
POST   /config/llm/profiles/{id}/default → LLMProfile
POST   /config/llm/profiles/{id}/test → { ok, error?, latency_ms? }
GET    /config/system/tushare         → TushareSystemConfig
GET    /config/external-call-audits   → ExternalCallAudit[]
GET    /backup/list                   → BackupFile[]
POST   /backup/database               → BackupFile
POST   /backup/export-table           → TableExportResult
GET    /themes                        → Theme[]
POST   /themes                        → Theme
PATCH  /themes/{id}                   → Theme
DELETE /themes/{id}                   → Theme
GET    /themes/{theme_id}/members     → ThemeMember[]
POST   /themes/{theme_id}/members     → ThemeMember
DELETE /themes/{theme_id}/members/{ts_code} → { removed }
GET    /watchlist                     → WatchlistRow[]
POST   /watchlist                     → WatchlistRow
DELETE /watchlist/{ts_code}           → WatchlistRow
GET    /watchlist-groups              → WatchlistGroup[]
POST   /watchlist-groups              → WatchlistGroup
PATCH  /watchlist-groups/{id}         → WatchlistGroup
DELETE /watchlist-groups/{id}         → WatchlistGroup
GET    /instruments/types             → InstrumentType[]
GET    /instruments                   → InstrumentRow[]
POST   /instruments                   → InstrumentRow
GET    /alert-rules                   → AlertRuleListResponse (unwrapList → AlertRule[], item 未 zod)
POST   /alert-rules                   → AlertRule
GET    /alert-rules/{id}              → AlertRule
PATCH  /alert-rules/{id}              → AlertRule
DELETE /alert-rules/{id}              → AlertRule
GET    /alert-rules/{rule_id}/triggers → AlertTriggerListResponse (unwrapList, 未 zod)
GET    /action-queue                  → ActionQueueListResponse (unwrapList, 未 zod)
POST   /action-queue/{id}/ack         → ActionQueueItem
POST   /action-queue/{id}/resolve     → ActionQueueItem
GET    /trade-plans                   → TradePlanListResponse (unwrapList → TradePlan[], 未 zod)
POST   /trade-plans                   → TradePlan
GET    /trade-plans/{id}              → TradePlan
POST   /trade-plans/{id}/link-trade   → TradePlan
GET    /decision-journal              → DecisionJournalSummary
POST   /trade-journal/analyze         → TaskRunEnqueueResponse
GET    /iwencai/query                 → IwencaiResponse
GET    /iwencai/status                → { x_claw_configured: boolean }
GET    /meta                          → MetaPayload
GET    /health                        → { status: string }
```

---

## Part B — 16 个 zod 端点字段级 shape(后端 response_model 逐字段对齐)

### reports(`schemas/reports.ts` + `citation.ts`)
- `GET /reports`(list,unwrapList)→ `reportRow[]`;`GET /reports/premarket/latest`、`GET /reports/{id}` → `reportDetail`。
- **reportRow**: `id:int`, `legacy_report_id:int?`, `family_id:int|null=null`, `user_id:int|null`, `account_id:int?`, `portfolio_id:int|null=null`, `report_type:str`, `title:str`, `file_path:str|null`, `status:str`, `generated_at:str`, `created_at:str`, `subject_ts_code:str?`
- **reportDetail** = reportRow + `content_markdown:str`, `updated_at:str?`, `sections: reportSection[]?`, `citations: unknown[]?`, `confidence:num?`, `model:str?`, `audit_id:(str|int)?`, `external_audit_id:(str|int)?`, `missing_sections:str[]?`
- **reportSection**: `key:str`, `title:str`, `content:str|null`, `status:str`, `missing_reason:str|null`, `citations: citation[]?`
- **citation**(全 nullish): `id,object_asset_id,audit_id:(str|int)`;`news_id,raw_news_id,confidence,similarity_score:num`;`kind,type,source,source_type,provider,title,name,source_role,url,time,timestamp,created_at,published_at,date,detail,summary,section:str`

### quant(`schemas/quant.ts`)
- `GET /quant/factors` → `quantFactorCatalog`: `rows: quantFactorDefinition[]`, `total:int`, `limit:int`, `offset:int`, `counts: Record<str,int>?`, `query_version:str?`
- **quantFactorDefinition**: `id:str`, `nickname:str?`, `zoo:str`, `formula:str?`, `theme:str[]?`, `columns_required:str[]?`, `extras_required:str[]?`, `requires_sector:bool?`, `universe:str[]?`, `frequency:str[]?`, `decay_horizon:num?`, `min_warmup_bars:num?`, `guard_status:str?`, `license:str?`, `citation:str?`
- `GET /quant/backtest/runs/{id}` → `quantBacktestRunLookup`(大,嵌套):`equity:{date,equity?,drawdown?}[]`、`monte_carlo:{p_value?,...}`、`sharpe_ci`、`walk_forward` —— **逐字段以 `schemas/quant.ts` 为准**(本表不全展开)。

### portfolio valuation(`portfolioValuationModel.ts`,数字字段均 `coerce.number().finite().nullable().optional()`)
- `GET /analytics/portfolio/valuation` → `{ details: detail[], summary:{ verdict_counts:Record<str,int>, cheapest:detail[], most_expensive:detail[] }, fetched_at:str? }`
- **detail**: `ts_code:str`, `latest_trade_date:str?`, `pe_ttm,pb,pb_lf,growth_pct,peg,pe_anchor,anchor_deviation_pct,years_to_anchor:num|null?`, `verdict:str?`, `reason:str[]`(缺省 []), `samples:int?`, `fetched_at:str?`, `valuation_percentile,pe_percentile,pb_percentile:num|null?`

### research conclusions(`researchConclusionModel.ts`)
- `GET /analytics/research/factor-conclusions` → `{ horizon_days:num?, window_days:num?, items:conclusionRow[], strong_factors:conclusionRow[], weak_factors:conclusionRow[], errors:{factor:str?,error:str?}[] }`(passthrough)
- `GET /analytics/research/event-conclusions` → `{ ts_code:str?, days:num?, samples:num?, source_conclusions:conclusionRow[], event_type_conclusions:conclusionRow[], highlights:Record<str,unknown> }`(passthrough)
- **conclusionRow**(全 nullish): `factor,key,label,effectiveness,conclusion,warning:str`;`samples,dates,validated,pending,horizon_days,window_days,days,win_rate,mean_rank_ic,positive_rank_ic_ratio,mean_spread,top_beats_bottom_ratio,avg_score,avg_t1_return_pct,avg_t5_return_pct,research_weight,confidence:num`;`audit_id:(str|int)?`;`citations: citation[]?`
- `GET /recommendations` → `recommendationRow[]`: `id:int`, `ts_code:str`, `action:str`, `rationale:str?`, `status:str`, `recommended_at:str`, `reference_price,target_price,actual_return:num?`, `evaluated_at:str?`, `notes:str?`
- `GET /recommendations/stats` → `{ total_evaluated,success,failed,evaluated:int(缺省0), win_rate:num?, avg_return:num? }`
- `POST /recommendations/evaluate` → `{ evaluated_count:int(缺省0), details:{ id:int?, skipped:bool?, reason:str?, actual_return:num?, floating_return:num?, due_date:str?, status:str? }[] }`

### report readiness(`reportReadinessModel.ts`,coerce + catch 多)
- `GET /analytics/report-readiness/scan`、`POST /analytics/report-readiness/repair` → `{ target_count:int(0), targets:str[], repair:bool, summary:{count,ready,blocked,with_actions:int, grades:Record<str,int>}, items:readinessRow[], repaired:repairRow[] }`
- **readinessRow**: `ts_code:str`, `generated_at:str?`, `score:num?`, `grade:str?`, `can_generate:bool(缺省 false)`, `blocking:issue[]`, `warnings:issue[]`, `recommended_actions:action[]`, `summary:{data_quality_grade:str?,data_quality_score:num?,current_price:num?,quote_time:str?,composite_score:num?,missing_factors:str[],event_samples:num?}`, `data_quality:unknown?`
- **issue**: `kind,key,label,status,reason:str?`, `items:str[]`, `samples:num?`；**action**: `action,key,label,reason:str?`
- **repairRow**: `ts_code:str`, `actions:{action:str?,ok:bool(false),error:str?,result:unknown?}[]`, `improved_score:num?`

### send-report(`reportNotificationModel.ts`)
- `POST /notifications/send-report` → `{ report_id:int, any_ok:bool(缺省 false), results:{ channel:str, ok:bool(false), target:str?, error:str?, log_id:int?, attempt_count:int? }[] }`

### financial indicators(`financialIndicatorModel.ts`,passthrough)
- `GET /stocks/{ts_code}/financial-indicators` → `row[]`(数组): `ts_code:str`, `end_date:str`, `ann_date:str?`, `report_type:str?`, `roe,grossprofit_margin,netprofit_margin,debt_to_assets,current_ratio,quick_ratio,eps,bps,ocfps:num|null?`, `created_at:str?`, `updated_at:str?`（允许额外键）
