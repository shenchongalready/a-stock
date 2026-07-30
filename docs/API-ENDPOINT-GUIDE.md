# 后端端点选型指南（给前端）

> **用途**：让前端**对着这份表自查、纠正调用、挑最合适的端点**。路由 method/path 的完整集合与数量以版本控制内的 `contracts/api-route-manifest.json` 为准；本指南只按业务域解释**作用 + METHOD path + 响应模型 + 鉴权 + 备注**，并标出**重叠 / 废弃**。
> **完整字段级 schema 不在此重抄**——以运行时 `/openapi.json`、`contracts/api-route-manifest.json` 和对应 response model 为机器真相；跨端公开语义以 [`CONTRACT-FINAL.md`](CONTRACT-FINAL.md) 为唯一权威。本指南补的是 OpenAPI 没有的**「作用 + 该用哪个别用哪个」**。
> 本文档是**人读选型指南、非契约真相源**；字段或行为变化必须先走权威契约和 Gitea Issue。

---

## 0. 通用约定（先读，省 80% 困惑）

1. **统一信封**：所有响应是 `ApiEnvelope`：`{ok, data, error?, meta?}`。前端解 `data`；失败看 `error`。
2. **账户用 `account_id`，不要 `portfolio_id`/`family_id`** —— 后者在 analytics/portfolio 全线**已弃用**（仍接受但勿用）。
3. **同步 vs 异步**：很多写操作有 `POST /x`（直跑、可能慢）和 `POST /x/async`（入队、返 `TaskRunEnqueueResponse` 带 `task_id`）。**重活一律走 `/async` + 轮询 `GET /tasks/{task_id}`**，别阻塞 UI。`idempotency_key` 防重复入队。
4. **读 vs 入库**：`GET /stocks/{ts_code}/daily-quotes` 是**读库**；`POST /market/daily-quotes/sync` 是**入库**（运维/同步用）。前端展示一律用 `/stocks/*` 读端点。
5. **实时 vs 收盘**：`GET /quote/realtime`（腾讯实时、含盘中）vs `GET /stocks/{ts_code}/daily-quotes`（收盘库存）。`realtime=true` 参数=取实时价（含交易中），`false`=收盘快照。
6. **鉴权**：标「用户」的要登录态（cookie session 或 API token）；「管理员」要 admin；「公开」无需登录。
7. **`/admin/*` / system / scheduler / timescale / backup = 运维后台专用，前端业务页一般不调**（见 §O）。

---

## 1. 选型决策速查（「太乱了」就看这里）

| 你想做 | 用这个 | 别用 / 注意 |
|---|---|---|
| 组合**当前**风险敞口（行业/风格/个股占比） | `GET /analytics/portfolio/risk-exposure?account_id=` | `/investment-accounts/risk` 是它的快捷版（默认参数）；要调 `max_weight` 等用 analytics 版 |
| 组合**过去**业绩归因（什么因子驱动了收益） | `GET /analytics/portfolio/attribution?account_id=` | 不是回测、不是调仓 |
| 组合**历史**净值回测（固定权重跑过去曲线） | `GET /analytics/portfolio/backtest?account_id=` | 研究组合（非实账）回测用 `POST /research-portfolios/{id}/backtest` |
| 组合**未来**调仓建议（风险约束优化目标权重） | `GET /analytics/portfolio/rebalance?account_id=` | 低置信、研究性；容量 `capacity` 永久 null（无执行数据） |
| 组合压力测试 + 跌幅预算 | `GET /analytics/portfolio/risk-snapshot?account_id=` | 比 risk-exposure 多压力/预算参数 |
| 持仓权重优化建议 | `GET /analytics/portfolio/position-suggestions?account_id=` | `/investment-accounts/position-suggestions` 是快捷版 |
| 个股因子值（即时） | `GET /analytics/stocks/{ts_code}/factors` | `include_external=true` 才外呼东财分红、否则物化读 |
| 个股因子长期有效性（IC/分位） | `GET /analytics/stocks/{ts_code}/factor-history-summary` | 与上条不重叠：一个是值、一个是有效性 |
| 实时行情（一只/多只） | 多只 `GET /quote/realtime?ts_codes=`；一只 `GET /quote/realtime/{ts_code}` | — |
| 历史日线 | `GET /stocks/{ts_code}/daily-quotes` | 不是 `/market/*/sync`（那是入库） |
| 新闻列表（简单筛选） | `GET /news` | 全文搜索 + 翻页用 `GET /news/search`（游标分页） |
| 我的持仓新闻 | `GET /news/holdings?account_id=` | 专路，内部聚合持仓 ts_codes |
| 个股事件 | `GET /events/impacts?ts_code=` 或 `GET /events/by-stock/{ts_code}` | **两者同数据、两种写法、选一**；多维关联用 `/events/chains` |
| 现金流 / 持仓 / 交易（实账） | `/investment-accounts/cash-flows`、`/positions`、`/trades` | **旧 `/cash-flows*` 已 410 弃用** |
| 同步账户持仓行情 | `POST /market/holdings/sync/account` | **旧 `/market/holdings/sync` 已 410** |
| 自选股 vs 看板分组 vs 主题 | `/watchlist`（自选）/ `/watchlist-groups`（账户级分组）/ `/themes`（全局多层级+权重分类库） | 三者维度不同、别混 |
| 生成盘前 AI 报告 | `POST /reports/premarket/generate/async` | 重活、走 async + 轮询 `/tasks/{id}` |
| 看任务进度 | `GET /tasks` / `GET /tasks/{task_id}` | 所有 async 入队后在这看 |

**研究组合 vs 投资账户**：`/research-portfolios/*` = 仿真/目标组合（可编辑权重、对标、回测）；`/investment-accounts/*` = 真实账户（持仓/交易/现金流）。研究用前者，记账用后者。

---

## 2. 废弃 / 410 Gone（前端务必移除）

- `POST/GET /cash-flows`、`GET /cash-flows/summary` → 用 `/investment-accounts/cash-flows`
- `POST /market/holdings/sync`、`POST /market/holdings/sync/async` → 用 `/market/holdings/sync/account[/async]`
- 所有 analytics/portfolio 端点的 `portfolio_id` / `family_id` 参数 → 用 `account_id`
- `/health/db` 里的 DuckDB、`/admin/analytics-store/status` = 已废弃遗留系统

---

## A. 鉴权与会话（auth_routes）

| METHOD path | 作用 | 模型 | 鉴权 | 备注 |
|---|---|---|---|---|
| GET `/auth/status` | 系统认证状态（有无管理员/开放注册） | AuthStatus | 公开 | 前端**必调**、引导登录/注册 |
| GET `/auth/me` | 当前用户信息 | AuthUser | 用户 | 前端**启动调** |
| POST `/auth/login` | 登录（设 session cookie） | LoginResult | 公开 | 热路径 |
| POST `/auth/logout` / `/auth/logout-all` | 登出 / 登出所有设备 | OkResult | 用户 | — |
| POST `/auth/register` | 注册（需邀请码） | AuthUser | 公开 | 邀请制 |
| POST `/auth/bootstrap-admin` | 初始化首个管理员 | AuthUser | 公开 | 一次性、初装后禁用 |
| GET/DELETE `/auth/sessions[/{id}]` | 会话列表 / 吊销 | AuthSessionRow | 用户 | 设备管理 |
| GET/POST/DELETE `/auth/tokens[/{id}]` | API 令牌 增删查 | ApiTokenRow | 用户 | 编程访问 |
| POST `/auth/password-reset/consume` | 消费重置码改密 | PasswordResetConsumeResult | 公开 | 忘记密码 |
| `/admin/users`、`/admin/invites*`、`/admin/password-resets`、`/admin/audit-logs` | 用户/邀请/重置/审计 | — | 管理员 | **管理后台** |

---

## B. 个股数据与行情读取（stock_routes / quote_routes）

| METHOD path | 作用 | 模型 | 鉴权 | 备注 |
|---|---|---|---|---|
| GET `/stocks/search?q=` | 模糊搜个股（code/名/行业/别名） | StockSearchHit[] | 公开 | — |
| GET `/stocks/{ts_code}` | 个股基本信息 | — | 公开 | 无元数据 404 |
| GET `/stocks/{ts_code}/daily-quotes` | 历史日线（倒序） | DailyQuoteRow[] | 公开 | 展示用这条、非 /market sync |
| GET `/stocks/{ts_code}/daily-basic` | 每日基本面 | — | 公开 | — |
| GET `/stocks/{ts_code}/adj-factors` | 复权因子 | AdjFactorRow[] | 公开 | — |
| GET `/stocks/{ts_code}/financial-indicators` | 财务指标 | FinancialIndicatorRow[] | 公开 | — |
| POST `/stocks/{ts_code}/analyze[/async]` | 个股 AI 分析（直/异） | StockAnalysisResult / TaskRunEnqueueResponse | 用户 | 重活走 async；`skip_llm` 仅算不生成文本 |
| GET `/quote/realtime?ts_codes=` | 批量实时行情 | RealtimeQuote[] | 公开 | 腾讯源 |
| GET `/quote/realtime/{ts_code}` | 单只实时 | RealtimeQuote | 公开 | 详情页 |
| GET `/quote/intraday/{ts_code}` | 盘中分钟行情 | IntradayQuoteResponse | 公开 | {today/previous points} |
| GET `/quote/fund-flow/{ts_code}` | 个股资金流（分时 klt） | FundFlowResult | 公开 | 行业流向看 `/market/industry-fund-flow` |
| GET `/hot/stocks` / `/hot/strong` / `/hot/concepts` | 热股榜 / 强势筛 / 热门概念 | HotStocks/HotConcepts | 公开 | THS 源、三维度 |

---

## C. 组合分析（analytics_routes · portfolio 系，前端最易选错）

| METHOD path | 作用 | 模型 | 鉴权 | 备注 |
|---|---|---|---|---|
| GET `/analytics/portfolio/overview` | 组合总览（净值/收益） | PortfolioOverview | 用户 | `realtime` 默认 true |
| GET `/analytics/portfolio/valuation` | 持仓估值汇总 | ValuationResult | 用户 | — |
| GET `/analytics/portfolio/risk-exposure` | 风险敞口（风格+行业+个股） | PortfolioRiskExposure | 用户 | 完整版（可调参） |
| GET `/analytics/portfolio/risk-snapshot` | 风险快照（压力+跌幅预算） | PortfolioRiskSnapshot | 用户 | `max_single_weight/industry_weight/drawdown_budget` |
| GET `/analytics/portfolio/position-suggestions` | 持仓权重优化建议 | PositionSuggestionResponse | 用户 | — |
| GET `/analytics/portfolio/attribution` | 业绩归因（过去、按账户） | Attribution | 用户 | 12 月窗、`portfolio_id` 弃用 |
| GET `/analytics/portfolio/backtest` | 固定权重净值回测 | Backtest | 用户 | 250 交易日、`as_of` 持仓时点 |
| GET `/analytics/portfolio/rebalance` | 调仓建议（风险约束+可选 alpha） | Rebalance | 用户 | 低置信；`capacity` 永 null；`turnover_max` 可放宽 |
| GET `/analytics/market/regime` | 市场制度（涨跌时段识别） | MarketRegime | 公开 | — |
| GET `/analytics/market/breadth` | 市场宽度（涨跌家数） | MarketBreadth | 公开 | `date` 默认最新交易日 |

**选型**：当前风险=risk-exposure；要压力/预算=risk-snapshot；过去归因=attribution；历史回测=backtest；未来调仓=rebalance。别混。

---

## D. 个股分析与因子（analytics_routes · 个股系）

| METHOD path | 作用 | 模型 | 鉴权 |
|---|---|---|---|
| GET `/analytics/stocks/{ts_code}/factors` | 因子快照（物化/可外呼） | FactorSnapshot | 公开 |
| GET `/analytics/stocks/{ts_code}/factor-history-summary` | 因子历史有效性（IC/分位） | — | 公开 |
| GET `/analytics/stocks/{ts_code}/data-quality` | 数据质量评分 | StockDataQuality | 公开 |
| GET `/analytics/stocks/{ts_code}/risk-score` | 风险评分 | StockRiskScore | 公开 |
| GET `/analytics/stocks/{ts_code}/valuation-percentile` | 估值百分位（3 年） | ValuationPercentile | 公开 |
| GET `/analytics/stocks/{ts_code}/valuation-verdict` | 估值裁定（PE 锚点） | ValuationVerdict | 公开 |
| GET `/analytics/stocks/{ts_code}/financial-trends` | 财务趋势（ROE/增速） | — | 公开 |
| GET `/analytics/stocks/{ts_code}/industry-comparison` | 行业对标排名 | IndustryComparison | 公开 |
| GET `/analytics/stocks/{ts_code}/report-input-snapshot` | 报告输入集合快照 | — | 用户 |
| GET `/analytics/stocks/{ts_code}/report-readiness` | 报告就绪状态 | — | 公开 |
| POST `/analytics/stocks/{ts_code}/report-inputs/repair` | 修复单股报告输入 | — | 公开 |
| GET `/analytics/report-readiness/scan` | 批量就绪扫描（账户/清单） | ReportReadinessResult | 用户 |
| POST `/analytics/report-readiness/repair` | 批量修复 | ReportReadinessResult | 用户 |
| GET `/analytics/events/factor-stats` | 事件因子统计 | EventFactorStats | 公开 |
| GET `/analytics/research/factor-conclusions` | 因子研究结论（预测力） | FactorConclusions | 公开 |
| GET `/analytics/research/event-conclusions` | 事件研究结论 | EventConclusions | 公开 |
| GET `/analytics/risk-model/factor-direction-monitor/latest` | 因子方向监控快照 | — | 公开 |

**量化/技术**（quant_routes / technical_backtest_routes）：`GET /quant/factors`（因子目录）、`POST /quant/factors/bench`（单因子验证·异步）、`POST /quant/backtest/runs`（组合策略回测·异步）+ `GET /quant/backtest/runs/{run_id}`；`GET /technical/{ts_code}/indicators|signals`（MA/RSI/MACD 指标/信号）、`POST /backtest/ma-cross|rsi`（参数回测）。

---

## E. 投资账户（account_workspace_routes · 实账记账）

| METHOD path | 作用 | 模型 | 鉴权 | 备注 |
|---|---|---|---|---|
| GET/POST `/investment-accounts` | 列出 / 创建账户 | InvestmentAccount | 用户 | — |
| PUT `/investment-accounts/{id}` | 更新账户 | — | 用户 | — |
| GET `/investment-accounts/overview` | 账户概览（净值/收益/持仓数） | AccountOverview | 用户 | 汇总指标 |
| GET `/investment-accounts/positions` | 持仓明细 | AccountPosition[] | 用户 | 逐股 |
| GET/POST `/investment-accounts[/{id}]/trades` | 交易 列出/录入 | AccountTrade | 用户 | 手动录入 |
| GET/POST `/investment-accounts[/{id}]/cash-flows` | 现金流 列出/录入 | CashFlowRow | 用户 | 替代废弃 `/cash-flows` |
| GET `/investment-accounts/reviews` | 账户评审 | AccountReview[] | 用户 | — |
| GET `/investment-accounts/risk` | 风险敞口（快捷） | PortfolioRiskExposure | 用户 | 完整版用 analytics |
| GET `/investment-accounts/position-suggestions` | 持仓建议（快捷） | PositionSuggestionResponse | 用户 | 完整版用 analytics |
| GET `/investment-accounts/news` | 持仓新闻 | AccountNewsResult | 用户 | — |
| POST `/investment-accounts/recalculate` | 重算持仓成本 | AccountRecalcResult | 用户 | 改历史交易后调 |

---

## F. 研究组合（research_portfolio_routes · 仿真）

CRUD：`GET/POST /research-portfolios`、`GET/PUT/DELETE /research-portfolios/{id}`、`POST .../archive|copy`。
建组合入口：`POST .../from-account-snapshot`（导实账）、`.../from-position-suggestions`（导算法建议）。
分享：`GET .../shared-with-me`、`GET/POST .../{id}/shares`、`POST/DELETE .../shares/{share_id}/copy|（撤销）`。
持仓：`PUT/DELETE .../{id}/positions[/{ts_code}]`。
分析：`GET .../{id}/compare`（vs 实账）、`POST .../{id}/backtest`、`GET .../{id}/rebalance-draft`、`GET .../{id}/risk-budget`。
全部「用户」鉴权。**与投资账户区别**：这里是可编辑的目标/模拟组合，回测/对标用这套；实账记账用 §E。

---

## G. 新闻与事件（news_event_routes / macro_event_routes）

| METHOD path | 作用 | 模型 | 鉴权 | 备注 |
|---|---|---|---|---|
| GET `/news` | 新闻列表（简单筛选） | NewsRow[] | 公开 | 无分页指针 |
| GET `/news/search` | 全文搜索（游标分页） | NewsSearchResponse | 用户 | 搜索用这条 |
| GET `/news/holdings?account_id=` | 持仓新闻 | NewsHoldingsResult | 用户 | 聚合持仓 |
| GET `/news/{id}/object-refs` | 新闻附件 | — | 用户 | — |
| POST `/news/{id}/state` | 个人标记（已读/收藏/隐藏） | — | 用户 | — |
| POST `/news/sync[/async]` | 同步新闻（直/异） | NewsSyncResult | 用户 | 重活走 async |
| GET `/events/impacts?ts_code=` / `/events/by-stock/{ts_code}` | 个股事件冲击 | EventImpactRow[] | 公开 | **同数据两写法、选一** |
| GET `/events/chains` | 事件链（多维关联） | EventChainsResponse | 公开 | theme/ts_code/置信度 |
| POST `/events/sync-market-signals[/async]` | 市场信号→事件 | — | 用户 | — |
| GET `/macro/event-probabilities` | 宏观事件概率 | MacroEventProbabilitiesResponse | 公开 | 独立于微观事件链 |
| POST `/workflows/event-driven-report/async` | 事件驱动报告 | — | 用户 | 复杂 workflow |

> 其余 `/events/backfill-*` / `/news/postprocess|theme-tags/backfill` = **运维回填、前端不用**（多为管理员/异步长任务）。

---

## H. 主题 / 自选 / 看板（theme_routes / stock_routes watchlist）

- **自选**：`GET/POST /watchlist`（upsert）、`DELETE /watchlist/{ts_code}`，按 `account_id`+`group_id` 组织。
- **看板分组**：`GET/POST /watchlist-groups`、`GET/PUT/DELETE /watchlist-groups/{id}`（账户级、扁平、可绑 `theme_id`）。
- **主题库**：`GET/POST /themes`、`GET/PATCH/DELETE /themes/{id}`、`GET/POST/DELETE /themes/{id}/members[/{ts_code}]`（全局、多层级 `parent_id`、成员带 `weight`）。
- **三者区别**：自选=我关注的票；看板分组=账户内分组视图；主题=全局分类库（带权重、可层级）。

---

## I. 预警与待办（alert_rule_routes）

- 规则：`GET/POST /alert-rules`、`GET/PATCH/DELETE /alert-rules/{id}`（`rule_type`+`params` 字典、`comparator`+`threshold_value`）。
- 触发历史：`GET /alert-rules/{id}/triggers`（只读日志）。
- 待办队列：`GET /action-queue`、`POST /action-queue/{id}/ack|resolve`（ACK→RESOLVE）。
- **区别**：触发历史是日志；action-queue 是要你处理的待办。

---

## J. 决策 / 交易日志 / 影子（decision_journal / trade_journal / shadow）

- 交易计划：`POST/GET /trade-plans`、`GET/PATCH /trade-plans/{id}`、`POST /trade-plans/{id}/link-trade`；汇总 `GET /decision-journal`。
- 交易日志分析：`POST /trade-journal/analyze`（异步、支持 CSV/XLSX 上传 base64/multipart）。
- 影子账户：`POST /shadow-account/analyze`（异步、导对标账户做因子/策略验证）、`GET /shadow-account/{id}`。
- 全「用户」鉴权。

---

## K. 报告 / 通知 / 任务 / 调度（operations_routes）

| METHOD path | 作用 | 鉴权 | 备注 |
|---|---|---|---|
| POST `/reports/premarket/generate/async` | 生成盘前 AI 报告 | 用户 | 核心、走 async |
| GET `/reports` / `/reports/{id}` / `/reports/premarket/latest` | 报告 列表/详情/最新 | 用户 | — |
| PUT `/reports/{id}/status` | 报告状态（已读/存档） | 用户 | — |
| GET `/notifications/channels` / `/logs` | 通知渠道 / 日志 | 公开/用户 | — |
| POST `/notifications/test` / `/send-report` | 测试通知 / 发报告 | 用户 | — |
| GET `/tasks` / `/tasks/{id}` | 任务队列 / 详情 | 用户 | **所有 async 在这看进度** |
| POST `/tasks/{id}/cancel` | 取消任务 | 用户 | — |
| GET `/tasks/types` | 任务类型目录 | 公开 | — |
| GET `/scheduler/status` / `/runs` | 调度器状态 / 运行历史 | 公开 | 诊断可用 |
| POST `/scheduler/start|stop`、PUT/POST `/scheduler/jobs/{name}/*` | 调度器控制 | 管理员 | **运维专用** |

---

## L. 配置 / LLM（config_routes / llm_routes）

- LLM 配置：`GET /config/llm/providers`、`GET/POST /config/llm/profiles`、`PUT/DELETE /config/llm/profiles/{id}`、`POST .../{id}/default|test`（用户、改动需二次确认 `confirm`）。
- LLM 对话：`POST /llm/chat`（核心 AI 问答）、`GET /llm/calls`（调用历史）。
- Tushare 状态：`GET /config/system/tushare`（用户查状态）；`PUT/POST /admin/config/system/tushare[/test]`（**管理员**改 token/速率）。
- 外呼审计：`GET /config/external-call-audits`（成本追踪）。

---

## M. 基本面 / 股票元 / 推荐（management_routes）

- 股票元：`GET /instruments/types`、`GET /instruments`、`GET /instruments/{ts_code}`（公开，行情基础）；`POST /instruments`（导入工具、前端少用）。
- 财报：`GET /fundamentals/{ts_code}/income|balance|cashflow`、`GET /fundamentals/{ts_code}/cache-status`（公开）。
- 推荐记录：`GET/POST /recommendations`、`GET /recommendations/stats`（用户）；`POST /recommendations/evaluate`（管理员·绩效）。
- **运维专用**：`/backup/*`、`/fundamentals/incremental-sync/*`；**废弃**：`/cash-flows*`（410）。

---

## N. 研究数据 / 资金 / 公告（research_data_routes，公开外部数据）

研报：`GET /research/list`、`POST /research/download/{info_code}`、`GET /research/insights/{info_code}` + `/async`、`GET /research/stocks/{ts_code}/signals`。
外部源个股：`GET /capital/stocks/{ts_code}/snapshot`（东财资金层）、`/analytics/stocks/{ts_code}/eps-forecast`（同花顺）、`/analytics/stocks/{ts_code}/concept-attribution`（百度）。
公告洞察：`GET /analytics/stocks/{ts_code}/announcement-insights`；回填/升级 `POST /analytics/announcement-insights/backfill|full-upgrade[/async]`（**运维、前端不用**）。

---

## O. 运维 / 管理后台（system_routes / market sync / admin —— 前端业务页一般不调）

这些是**运维、数据同步、对账、备份**端点，前端**普通业务页不用**（除少数健康检查）：

- **前端可用的少数**：`GET /health`、`GET /health/postgres`、`GET /meta`（启动取应用/LLM/Tushare 配置状态）、`GET /object-assets/{asset_id}/content`（下载有权限的资源）。
- **行情入库同步**（`POST /market/*/sync[/async]`、`/market/backfill`、`/market/incremental-sync`、`/market/trade-calendar/sync`、`/market/repair`、`/market/sync-jobs*`、`/market/reconcile-stale`、`/market/cleanup-orphan`）= 同步/运维。
- **数据源健康/覆盖/对账/重放/导出**（`/admin/data-sources/health*`、`/admin/data-sync/*`、`/admin/timescale/*`、`/admin/providers/health-snapshot`、`/admin/events/study-snapshot`）= 运维诊断。
- **新闻治理/对象资源**（`/admin/news/*`、`/admin/object-assets`、`/admin/object-access-audits`、`/admin/object-storage/status`）= 运维。
- **备份/基本面同步**（`/backup/*`、`/fundamentals/incremental-sync/*`）= 运维。
- `GET /market/dragon-tiger`（龙虎榜）、`GET /market/industry-fund-flow`（行业资金流）、`GET /iwencai/query`（自然语言查询）= 数据查询，前端按需可用。

完整运维端点清单 + 字段见 openapi.json（`tags` 区分）。

---

## 用法建议（给前端的自查流程）

1. **对照本表 §2 先删废弃**（`/cash-flows*`、`/market/holdings/sync`、所有 `portfolio_id`）。
2. **按 §1 速查纠正选型**（尤其 risk-exposure/attribution/backtest/rebalance 别混、快捷 vs 完整、读 vs 入库、实时 vs 收盘）。
3. **重活查有没有 `/async` 版**，有就走 async + `/tasks/{id}` 轮询。
4. **字段级 shape 对 openapi.json**（`/openapi.json`）自查请求/响应，本表只给作用 + 选型。
5. 发现端点作用不清或疑似缺口 → 建立 Backend Gitea Issue；涉及公开语义时先更新 `CONTRACT-FINAL.md`，未完成状态只登记到 `TASKS.md`。
