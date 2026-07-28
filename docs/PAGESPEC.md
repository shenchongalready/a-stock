# PAGESPEC(灵机终端 · 新前端页面规格)

> 9 页结构规格 = dev 重建的页面图纸。**视觉真相**逐块对 `web-next/投研终端-重构.dc.html`(给了行号);**数据真相**对 `../backend/FE-HANDOFF-026-contract-snapshot.md`(端点/字段)。守 `FRONTEND_TECHNICAL.md` 铁律(浅色/红涨绿跌/五态/provenance/`<Num>`/lightweight-charts/不伪造)。
> 创建 2026-06-24；2026-07-19 增个人设置 IA。当前 9 页:今日/个股/决策中心/组合/发现/市场/研究中心/个人设置/运维。

## 通用(AppShell)
**CLS 占位口径(FE-PERF-CLS-MULTIPAGE·2026-07-16)**:今日/个股/决策三页各卡 `DataBlock` 统一传 `skeletonHeight`(≈**1280×800 视口 MSW 稳定态量测高**,佐证 `web/screenshots/fe-perf-cls-multipage/heights.json`;内容长度方差大的卡如盘前简报取偏中值),消数据落地下移;新卡接 `DataBlock` 时同口径补此参(量法:`node scripts/cls-heights-probe.mjs`,dev:5174)。

**单条 Apple 磨砂顶栏**(`.dc 69–95`,sticky 52px,毛玻璃 `rgba(245,245,247,0.78)`+blur,`showChrome` 控显):左 logo「灵机终端」(`77`)+ **横向导航 tabs**(`79`,`navItems`——设计稿为**动态占位 5 项、未写死标签**;项目系 IA 决定:今日/个股/决策/组合/发现/市场/研究中心)+ ⌘K 搜索框(`85`,占位"搜代码 / 名称 / 主题",`openCmd`)+ 齿轮(`90`,`goSettings`→个人设置)+ 圆头像(`93`,`goLogin`→登录/锁屏)。ADMIN 另保留可发现的“运维”导航/⌘K 入口；普通 USER 不显示运维入口，但可进入个人设置。**无左侧导航**。内容区 `max-width:1320px` 居中(`<main>`)。页级 header 因页而异(Today 有 `Today/Hero` 刷新/生成简报 `103`;市场为 `mkTabs` 行;个股无独立 header)。顶栏上海秒钟只在标签可见且 `md` 实际展示时运行；后台/CSS 隐藏零 interval/commit，恢复立即校时。〔实现〕每数据块挂 `SourceBadge`+`FreshnessBadge`;深色卡 `#0a0e14` 仅用于指数条/市场带/CTA/图表(设计稿 `dark-scope`)。

## 1. 今日 `/`(`.dc 99–418`,main `101`)
顶部 `Today/Hero`(`104`):左 实时状态点 + `todayMeta`;右「刷新」+「生成今日简报」(`goLabRuns`→研究中心)。状态与上海交易边界响应式同步，只有集合竞价/连续交易可 live+pulse，午休/收盘/周末必须 neutral；活跃页跨上海 00:00、09:30、11:30、13:00、15:00 后，日期敏感 query 白名单各至多重取一次，未挂载页只标 stale，禁止全局刷新。
- **深色指令条**(`121`,dark-scope):① 实时大盘 index 轮播(`130`,横向滚动,`indicesLoop` **7 占位/未列指数名**,每卡 名称/代码/大号变色价/涨跌额/涨跌幅/迷你 spark,点击→市场;实现来源按 `/quote/realtime` 真路由标“腾讯行情·约 5 秒刷新”,**刷新频率不是延迟承诺**；`status=OK+正价` 只保证数值可展示，live/pulse 还须当前上海 session 可实时且 `quote_time` 属当前窗口；午休旧窗、收盘/周末、旧日/坏/缺时间保留冻结价但标“最新价/收盘价”neutral，停牌/未找到/错误继续诚实降级)② 我的组合 KPI 条(`148`,5 格 `portfolioKPIs`,设计稿仅标"8 只持仓·实时同步",**具体 KPI 名未定**)。〔实现〕`/quote/realtime`、`/quote/intraday/{ts_code}`、`/investment-accounts/overview`。
- **主仪表网格**(`166`,左 1.66fr / 右 1fr):
  - 左:**今日工作台**(`172`,原「今日待办」,FE-3 生命周期四组槽派活;**S2 已切 K-3 服务端分组** `GET /action-queue?group_by=lifecycle`):服务端 5 键(VERIFY/REPORT/EVENT/REVIEW/ALERT)→ 4 展示槽——待验证/待读研判/持仓·候选预警(**EVENT+ALERT 合并**:count 相加、top 按 priority ASC[小值=高优先·对齐服务端]取前 3)/复盘到期;每组**真 count**+top1 预览+直达(待验证→发现·FE-6,预警→决策中心,复盘→决策中心[复审裁定·对齐 B-5 决策日志]);"全部动作"→决策中心(D-9)。**actionable 分流**:VERIFY 伪 item(id=null/actionable=false/GO_VERIFY,来自 watchlist 非队列)点击直达个股(payload.ts_code 优先)、不渲 ack/resolve;真 item 渲「确认/完成」(POST `/action-queue/{id}/ack`、`/{id}/resolve` status=DONE|DISMISSED,invalidate 闭环;ACKED 显灰「已确认」)。段1 client 端归组与「待后端」占位已撤。行落点 FE-6:研判类→个股,其余守决策中心/ **自选盯盘密表**(`196`,`watchRows` 12,列 名称代码·现价·涨跌幅·近24日 spark·成交·换手·信号;行→个股;全部/持仓/异动 tab)/ **板块热力**(`239`,`sectors` 12,申万一级 6 列网格,涨红跌绿)。
  - 右:AI 盘前简报(`267`,情绪徽标+`briefingHead`+`briefingParas`+`briefingCites` 引用 chip;**FE-7 P2/K-5 → FE-047 覆盖重构:尾部「赛道要点」小节**——`sector_digests[{sector,status,reason?,points[{text,cites}]}]` 每结构赛道恒有一条(12/12),**按 status 五态分渲·★非 ready 不隐藏**:ready 正常块(sector 中文词表+要点+`cites→CitationChip`「新闻 #id」溯源)/no_actionable_signal·insufficient_news 灰态行/llm_omitted warn 警报徽标(我方质量漏)/invalid_citations「引用校验未过」;顶部双覆盖率「N/12 赛道全扫·M 个有实据观点」+`llm_omitted`>0 警报;空数组仅存量/总失败兜底(`sector_digests_meta.degraded` 分两态);**FE-049/016B 头部双徽标**:`report_dates` 口径徽标「行情截至 market_data_as_of(上一交易日)·新闻截至 news_cutoff_at」(盘前红线:行情=昨收非今日·null 不渲不造；时刻恒按 `Asia/Shanghai`，不随浏览器时区漂；坏装饰时间显异常/短横线且 raw 不透出、正文不退空)+`scope` 徽标(system=系统公共市场/user=个人账户))/ 今日优先级+待执行决策(`290`,`priorities` 4 + `decisions`)/ 市场宽度(`323`,涨跌 bar + ↑上涨/平/↓下跌 + 涨停/跌停 2 格)/ 待执行决策(`350`,`decisions`,"决策日志"→决策)/ 持仓相关新闻(`368`,`holdNews`;**FE-7/K-5:顶部「定向新闻」小节**——`GET /news?match_method=targeted_fetch` 查询上下文即定向语义,定向徽标+来源+新鲜度;A-3 未产诚实空态;**FE-HANDOFF-037 行级强度档(复审口径=首选:交集+锚)**:per-item 取「**持仓 ∩ matched_stocks**」交集 max confidence 派生档(非全量 max——防未持有标的强链误导·DE-FAB),徽标**必带锚标的**「确定关联·XX」[≥0.9 brand/≥0.85 info,title 带 ts_code];交集内无 ≥0.85 不显强度;持仓集合=`usePositions` 客户端交集,契约零动)/ 最近 AI 研报(`382`,`todayReports`+conf 徽标;FE-6:行=研判完成通知→个股验证工位 `subject_ts_code`、无标的→研报库档案,"研报库"→研究中心 `#sec-library` 锚点)。
- **市场快报带**(`402`,深色 TAPE,`tape`,→市场)。
- 〔实现〕端点:简报 `/reports/premarket/latest`(zod+ConfidenceMeter+CitationChip);待办 `/action-queue`;决策 `/trade-plans`;盯盘 `/watchlist`+`/quote/realtime`;板块热力数据源待确认(`/quote/sector-performance` 若无→登记 FE-HANDOFF);宽度涨跌家数→见跨端缺口⑤;新闻 `/news/holdings`;研报 `/reports`;快报 `/news` Top-N。
- 〔实现注〕设计稿右栏出现两处"待执行决策"(`307`/`350`),实现已合并为一处 `PriorityDecisions`(摘要行+跳决策中心,无完整决策卡,合 D-9;FE-3 落笔确认)。
- 铁律:Today 以摘要/跳转为主,但**设计稿确含自选盯盘密表 + 板块热力两块完整数据**(非"零表");每块挂来源/新鲜度。

## 2. 个股 `/s/:code`(`.dc 2185–2554`,grid 1fr / 320px)
**边界(FE-6)**:个股 = **向前看的验证工位**——研判完成通知(今日「最近 AI 研报」行/待办研判类行)落点此页;⌘K 输 6 位代码(裸码按 60/68/9→SH[920 除外]、00/2/30→SZ、4/8/920→BJ 推断后缀)直开本页;历史研判/复盘档案**不在此页**、归研究中心 §7;导航文案「验证工位 · 行情 · 九段研判」。
左主列:
- **Z1 SymbolHeader**(`2192`,`Symbol/Header`):名称+代码+**行业标签**+**生命周期徽标**(FE-4:`LifecycleBadge`,唯一源 `GET /watchlist`·K-2 只读·不在池不渲;「确认执行」离开 DRAFT → 服务端回写 DECIDED → invalidate watchlist 徽标即时刷新);大号变色价(44px)+涨跌额/幅+报价状态点(`status=OK+正价` 仅代表数值有效，只有当前上海交易窗口且 `quote_time` 同窗才实时/pulse；盘后保留价但显 neutral“收盘价”，SUSPENDED=停牌、NOT_FOUND=暂无行情、ERROR/未知=异常且不 pulse);关注 / 重新分析(`goLabRuns`)——未关注 POST `/watchlist`，已关注二次确认后 DELETE `/watchlist/{ts_code}`，取消关注=移出自选/当前生命周期而非归档;**风险评分 `risk` + 估值 `valVerdict`**;下方 **reading bars 两行**(交易统计 `tradeStats` 5 + 估值统计 `valStats` 5)。〔实现〕`/quote/realtime`(腾讯行情)、`POST/DELETE /watchlist`、`POST /stocks/{code}/analyze/async`。
- **Z2 SuperChart**(`2245`,深色):工具条 `chartModes`(分时/日/周/月 K)+`chartRanges`(区间)+`chartIndis`(指标 chip);crosshair `readout`(开高低收量)+十字光标 overlay;设计稿仅给 `{{chart}}` 占位。〔实现〕lightweight-charts;`/quote/intraday/{code}`、`/stocks/{code}/daily-quotes`、`/technical/{code}/indicators`。〔实现·沿用既往分时约定,非设计稿明文〕分时=中性价格线+黄均价线+昨收基线+下方量柱+09:30–15:00 轴。
- **Z3 结构化研判 9 段**(`2277`):`verdict` 各段 title/结论徽标/正文/置信度条;`2286`"每段附置信度与可信引用,反向风险灰显";CTA「采纳为决策卡」(`2305`→决策中心,引用按 `source_report_id` 继承)。**RETRACTED 竞态态**：详情合法 200 tombstone 时改显“报告已撤回”+原因/时间，正文/段落/引用/模型信息零渲染，采纳 CTA 隐藏，禁止显示“研判读取失败”。〔实现〕`stock_analysis` 报告端点、`CONTRACT-FINAL K-12`。
- **Z4 证据 tabs**(`2313`,`evTabs` 7):资金(主力近5日 `fundFlow`+五档盘口 `orderBook`)/ 估值(`evValuation` 分位条)/ 基本面(`evFundamental` 财务+同比)/ 因子(`evFactors` 全市场分位 0–100,`2390` 标注"经济先验·非已验证")/ 行业对标(`evIndustry` 同业 + `evPeers` 可比)/ 事件公告(`evEvents` 含 T+N 验证 + `evAnnounce`;**FE-5/K-4:通栏「产业链映射」子块**——topic/节点/relation_type+消费档[≥0.8 直接/≥0.6 间接]+验证统计投影[sample_n/hit_ratio/t_stat,**`horizon` 标实际窗口 T+1|T+3 防 fallback 语义漂移**;null→「验证统计待计算」]+`evidence_refs` CitationChip 溯源[四 kind:互动易确认/调研纪要确认/公告提及/新闻共现,点开 url];**无引用不渲断言**=evidence 空的映射整行不渲;仅 ACTIVE[后端硬过滤];〔实现〕`/analytics/stocks/{ts_code}/chain-mappings`)/ 新闻研报(`evNews`+`evResearch` 评级;**FE-7/K-5:快讯栏顶部「定向新闻」小节**——`/news?ts_code=&match_method=targeted_fetch`,定向徽标+空态诚实;**FE-HANDOFF-037 行级强度档已接**:快讯与定向行均按**当前 stock ts_code** 过滤 `matched_stocks` 条目取 max confidence 套档[≥0.9「确定关联」brand/≥0.85「提及关联」info],无 ≥0.85 不显;show-all 路径下不取别家链)。**估值/基本面主副查询分层**：主查询成功而分位/趋势副查询 loading、5xx、解析失败或缓存刷新失败时保留主证据，同时显“部分可用”+副查询专属重试；有旧副数据时显“可能滞后”，真空才显“暂无分位/趋势数据”，禁止再写“待后端”或静默吞错。〔实现〕资金 `/quote/fund-flow/{code}`、估值 `/analytics/stocks/{code}/valuation-{verdict,percentile}`、基本面 `/stocks/{code}/financial-indicators`+`/analytics/stocks/{code}/financial-trends`、因子 `/analytics/stocks/{code}/factors`、对标 `/market/dragon-tiger`、新闻 `/news`。
- **右栏 aside**(`2507`,sticky):自选 `railList`(点击切股,`/watchlist`)/ 关键指标快照 `keyStats` / 研判副驾 dark(AI 问答,`2544`"答案只在有引用时渲染")。

## 3. 决策中心 `/decision`(`.dc 422–669`)— 新增
顶部:关键摘要 `decSummary` 4 格(`426`)+ **闭环阶段导航** `decStages` 5 阶段箭头串联(`435`,切下方视图)。5 视图:
- **决策卡**(`decCards` `450`,3 列 `tradePlans`):每卡 名称/代码/状态chip/方向/目标仓位/计划价·现价·止损·目标/理由/置信bar/引用chips。动作严格服从 K-23：`DRAFT` 显调整+「确认执行」（模拟校验后只 finalize 到 ACTIVE），`ACTIVE|QUEUED` 显调整+成交关联，`FILLED|EXPIRED|ABANDONED` 只读；未知状态 fail-closed。部分成交沿服务端响应保持 `QUEUED`，只有累计达量的 `FILLED` 才可显示完成。**列表保留后端 `{rows,total,limit,offset}` 信封**，每页 50；状态筛选与页码写 URL `plan_status/plan_page`，显示真实范围/总量，翻页取消旧请求。采纳建卡用同步 single-flight，双击只允许一条 POST/一张 DRAFT，成功/失败均释放锁。〔实现〕`/trade-plans`、`CONTRACT-FINAL K-13/K-23`;采纳研判建卡引用按 `source_report_id` 继承。
- **决策日志**(`decJournal` `499`):暗色 `journalKPIs` 5 格 + 日志表(`511`"当初理由 vs 实际结果":日期/标的/方向/计划价/结果/裁定/依从,`journalRows`,"已实现盈亏含费税口径")。〔实现〕`/decision-journal` + `/trade-plans/{id}` 对账。
- **埋伏/预警**(`decAlerts` `534`):规则表(标的/类型/规则/当前/距触发/状态,`alertRows`,WIRED chip,"7 类规则全部已接入","+新建埋伏")。列表保留 `/alert-rules` 的 `{rows,total,limit,offset,price_basis}`，固定每页 50，URL `alert_page`，显示真实范围/总量并取消旧页；摘要全局量取 `total`，局部 TRIGGERED 只能标“本页”。成本价规则账户绑定等 `BE-HANDOFF-032` 落地后再接，不允许默认账户掩盖跨账户歧义。〔实现〕`CONTRACT-FINAL K-15`、`/alert-rules`(+`/{id}/triggers`),命中→今日待办。
- **行为偏差**(`decBias` `564`):左 交易画像 `biasProfile` 6 格("基于券商导出流水·纯规则计算")+ 右 `biasCards`(类型/严重度/score/bar/证据/metric)。整个 section 用稳定占位 `LazyMount(rootMargin="0px")`，进入视口前账户与任务历史零请求；进入后历史限定 `/tasks?task_type=trade_journal.analyze&limit=20`。上传链必须同步锁住“FileReader→POST”全段，accepted 后只轮询响应给出的 `/tasks/{id}`，done 才消费该 task result 并刷新 tasks+账户 reviews；不得从非轮询通用任务列表捞任意旧结果。〔实现〕`POST /trade-journal/analyze`→`GET /tasks/{id}`(evidence/`llm_used`)。
- **影子账户**(`decShadow` `603`):左 反推隐含策略 `shadowRules`(规则/置信/证据)+ 右 净值实际vs影子图 `equityCompare` + `shadowCompare` 4 格(actual→shadow/delta)。〔实现〕`POST /shadow-account/analyze`→精确 `/tasks/{id}`→`GET /shadow-account/{id}`；上传入口、409 接续、45 拍与 worker 结果真链已收口。
- **确认执行弹窗**(`hasConfirm` `647`):委托价/止损/目标 + 明示"**仅模拟,不会真实下单**;确认后写入决策日志并按 T+N 回填验证"。
- 铁律:决策类收口此页,今日/组合只留摘要跳转;**任何执行仅模拟、不触真实下单**(动作层红线)。

## 4. 组合 `/portfolio`(`.dc 1055–1460`)
顶部:**账户切换器** `curAccount`/`accountList`(`1060`,下拉切户+新建账户)+ **实盘/目标模式** `pfModeBtns`(`1078`);实盘时"未接券商 API·持仓由流水汇总"+导入 CSV+补录成交(`1083`)。暗色 stat 条 `pfStats` 5 格(`1093`)。`pfTabs`(`1105`)切视图,目标模式显"仅建议·不执行任何真实下单"警示(`1109`)。视图:
- **持仓/目标持仓**(`pfHoldings` `1118`):表 `holdings`(标的/数量/成本/现价/市值/浮动盈亏/权重,行→个股;FE-4:标的名旁 `LifecycleBadge`,watchlist 源·只读·不在池不渲)。〔实现〕`/investment-accounts/positions`。
- **交易流水**(`pfLedger` `1141`):表 `ledgerRows`(日期/方向/标的/数量/价格/金额)+补录成交。〔实现〕成交流水端点。
- **资金流水**(`pfCash` `1167`):表 `cashFlow`(日期/类型/说明/金额/余额;入金/出金/分红/手续费)。〔实现〕`/investment-accounts/cash-flows`(14 字段镜像 CashFlowRow)。
- **交易复盘**(`pfReview` `1188`):卡片 `reviewRows`(当初理由/计划/实际结果/复盘经验,行→个股)。〔实现〕复盘/`/decision-journal`。
- **组合估值**(`pfValuation` `1213`):暗色 `pfVal` 4(PE/PB+分位)+行业暴露 `pfValExp` 6。〔实现〕`/analytics/portfolio/valuation`(zod)。
- **对标**(`pfBench` `1240`):表 `benchRows`(指标/组合/沪深300/超额,近1年)。〔实现〕复用 `/analytics/portfolio/backtest?benchmark=000300.SH` 的 `benchmark` 子对象；有线就对标，无线诚实显“基准数据暂无”，不走已退役 `/benchmark`。
- **回测**(`pfBacktest` `1260`):暗色 `pfBtMetrics` 5+净值曲线 `btEquity`。〔实现〕组合回测端点。
- **风险态势**(`pfRisk` `1281`):左 风险评分 `riskGauge`+`riskScore`+`riskItems` + 右 风险因子暴露 `riskExposure`(CNE5 风格·相对基准,"约15%轻度欠预测")。〔实现〕`/analytics/portfolio/risk-snapshot`/`risk-exposure`。
- **归因**(`pfAttr` `1324`):左 收益归因因子贡献 `attrFactors` + 右 归因汇总 `attrSummary`(总超额/特异收益/残差)。〔实现〕`GET /analytics/portfolio/attribution?account_id=`，默认 trailing 12 月、按月末 PIT 回放，响应数值已是 percent；`t_stat` 当前恒 `null`，前端只显 `—`、不编造；`available=false` 走诚实空态，缺失期间与残差口径只消费服务端 `note`。
- **调仓建议**(`pfRebalance` `1358`):优化器调仓表 `rebalance`(当前/目标/差额/动作)+TCA `tcaRows`(佣金/价差/冲击/合计)+组合容量 `capacityInfo`(条件型 defer)+主动暴露 `activeExposure`。〔实现〕优化器/TCA 已接；capacity 内核已在但参数与公开契约未标定，当前公开层主动返回 `null`，前端只能诚实降级。
- **补录成交弹窗**(`tradeModal` `1428`):表单(方向/名称/代码/数量/成交价/日期,"未接券商 API·手动记一笔")。
- 铁律:持仓/盈亏红涨绿跌;实盘模式不下单、仅汇总流水;目标模式仅建议。

## 5. 发现 `/discover`(`.dc 1648–1759`)
3 tab(`dscTabs` `:1652`):**智能选股 / 主题赛道 / 自选分组**。
- **智能选股**(`:1659`):NL screener(自然语言条件 + 「解析选股」+ 已解析条件 chips + 结果表 标的/PE/PEG/ROE/主力净流入/匹配,行点击→个股)→ 〔实现〕`/iwencai/query`;**快速调研**(`:1694`,输入代码发起 9 段研判异步 · AgentRunTimeline)→ 〔实现〕`POST /stocks/{code}/analyze/async` + `/tasks`。
- **FE-1 一键入池(K-1)**:结果表 表头批量圈选(checkbox 全选/行选 + 批量条「已选 N + note 可填 + 加入候选池(N)」)+ 行级「候选」列 compact 入池;`source=SCREENER`、`source_ref_id=已解析查询快照`(非输入框实时值)。三入口同源共用件 `features/pool/AddToPoolButton` + `useAddWatchlistBatch`(POST `/watchlist/batch`,幂等:已在池/已持仓 skip 轻提示不报错,`created/skipped` 原因聚合);另两入口:市场页事件链 target chip 旁 `+`(`source=EVENT`、ref=事件链 id)、主题赛道行「成分入池」(整题最简形态:GET `/themes/{id}/members` → batch,`source=THEME`、ref=theme_id)。入池成功 invalidate watchlist(候选池计数刷新);个股页事件 tab 无影响标的行,EVENT 入口仅市场页(待 K-4/FE-5 后补)。
- **主题赛道**(`:1710`):主题列表(系统只读 / 自建可编辑层级+成分,成分数 + 涨跌)+「新建主题」。ADMIN 的 AUTO 收养候选必须来自独立 admin-only 候选列表；普通 `/themes` 不会返回 AUTO，后端 `BE-HANDOFF-030` 上线前不显示假候选/假按钮。〔实现〕`/themes`(+`/themes/{id}/members`)，待接 `/admin/themes/auto-candidates`。
- **自选分组**(`:1737`):2 列卡片(组名/kind/盈亏/数量)。新建组同步锁住校验→POST settle，全速双击只建一组；失败释放、人工重试只新增一 POST，不以名称强加唯一性。〔实现〕`/watchlist-groups` + `/watchlist`。
- **FE-2 候选池区块(K-1/K-2·D-7)**:tab 区下方**通栏固定区**(发现的终点容器,三入口+一池子自闭环 F-3)。按 stage 三组段(CANDIDATE/VERIFYING/VERIFIED,组头 LifecycleBadge+计数;stage 缺省旧行归 CANDIDATE=B-1 回填口径;DECIDED/HOLDING/ARCHIVED 不属此区)。密表列:名称代码/现价·涨跌幅(**QuoteCenter**,禁独立轮询)/来源徽标(选股 brand/事件 info/主题 live/手动·定向 neutral,未知显原文)/入池时间(`stage_changed_at‖created_at`)/note(行内编辑)/归档;行→个股。CRUD 限 K-1:**归档**(PATCH `{stage:"ARCHIVED"}`,可再入池)+**改 note**;**stage 只读**(服务端事件驱动·K-2),无手工流转按钮;成功 invalidate watchlist+action-queue(候选池计数与 FE-3 VERIFY 组同步刷新)。空池诚实 onboarding 空态(指去三入口);DataTable 内置虚拟化。

## 6. 市场 `/market`(`.dc 1465–1643`)
顶部 `mkTabs` 4 tab(`1469`)切 4 视图:
- **行情榜单**(`mkRank` `1476`):左 热度榜(`hotStocks`,#/标的/现价/涨跌幅/热度,行→个股);右 概念扩散(`hotConcepts`)+ 龙虎榜(`dragonTiger`,行→个股)。〔实现〕`/hot/stocks`、`/hot/concepts`、`/market/dragon-tiger`。
- **资金流**(`mkFlow` `1527`):行业资金净流入·今日(`industryFlow` 横条,红流入/绿流出,中线分界)。〔实现〕`/quote/fund-flow/industry`。
- **资讯 7×24**(`mkNews` `1550`):左 7×24 快讯(`newsFeed`,time/来源/情绪/关联代码,全部/持仓/利好 tab);右 概率温度计(`polymarket`,Polymarket 事件概率,`1587` 固定标注"非投资依据")。〔实现〕`/news` + `/macro/event-probabilities`，概率、截止日、更新时间与 disclaimer 均消费真字段。
- **事件链**(`mkEvents` `1603`):暗色叙事头(`eventChain` level/置信/narrative/summary)+ 催化剂→标的(`catalysts`,type/time/置信/targets;**FE-5/K-4:target 有 `mapping_id`+`mapping_confidence` 才标注「映射 N%」**[title 带 mapping_id 溯源],存量 legacy=null 常态→不标注诚实非造)。〔实现〕`/events/chains`(target 顶层 mapping 字段,契约 CONTRACT-FINAL K-4)。
- 铁律:榜单/资金/资讯/事件收口此页。
- 〔已删想当然〕原写"当前市场状态 regime@995""市场宽度@325"——**二者不在市场页设计稿**:regime 实为研究中心 `labRegime`(`992`,见 §7)、宽度属今日页(`325`)。市场页无 regime;亦无"强势榜 /hot/strong"(设计稿只有热度榜)。

## 7. 研究中心 `/lab`(原研究台)(`.dc 671–1051`)
**边界(FE-6)**:研究中心 = **向后看的档案库与研究设施**——历史研报/建议追踪复盘/研究结论收口此页;支持 URL hash 锚点(`/lab#sec-*`,⌘K「研究中心 · 档案库」组与今日「研报库 ›」直达 `sec-library`/`sec-recs`/`sec-conclusions`/`sec-backtest`);研判完成的「去看票」动作出本页 → 个股 §2;发起研究(生成简报/重新分析)属研究设施、落点本页;导航文案「档案库 · 研报 · 回测 · 量化」。
顶部 `labTabs`(`677`)切 **8 视图**:
- **研报库**(`labLibrary` `684`):左 报告列表 `reportLib`(类型/标题/主体/时间/模型/状态/conf;FE-4:`subject_ts_code` 旁 `LifecycleBadge` 档案行徽标·只读)+ 右 研判全文·引用回放 `reportSections`(9 段 key/置信bar/正文/引用)。列表后发生撤回时详情合法 200 tombstone 显“报告已撤回”+原因/时间，正文域零渲染，不得转错误态。〔实现〕`/reports`(zod)、`CONTRACT-FINAL K-12`。
- **建议追踪**(`labRecs` `745`):左 表 `recRows`(日期/标的[FE-4:旁挂 `LifecycleBadge`·只读]/动作/参考价/收益/状态)+ 右 暗色 `recStats` 4("建议→评估回填→胜率")。〔实现〕`/recommendations`(zod)+`/stats`+`POST /evaluate`。
- **研究运行**(`labRuns` `782`):3 张发起卡(个股研判/盘前简报/事件研报)+ 任务运行 `researchRuns`(AgentRunTimeline,name/type/状态/进度/step)。〔实现〕`/tasks`(+`/{id}` 轮询、`/cancel`)。
- **研究结论**(`labConclusions` `832`):左 因子总体结论 `factorConclusions`(因子/有效性/IC/样本)+ 右 事件类型结论 `eventConclusions`(类型/胜率/样本/平均)。〔实现〕`/analytics/research/factor-conclusions`、`/event-conclusions`(zod,无引用不渲染断言)。
- **报告就绪度**(`labReadiness` `866`):扫描表 `readinessRows`(标的/评级/就绪分/说明,"一键修复")。〔实现〕`/analytics/report-readiness/scan`(zod)+`POST /repair`(只调后端 `recommended_actions`)。
- **因子 Alpha Zoo**(`labFactors` `893`):左 因子目录 `factorRows`(因子/来源 alpha101·gtja191·qlib158·academic/IC/RankIC/IR/胜率/护栏)+ 右 暗色 IC 时序图 `icChart`。〔实现〕`/quant/factors`(zod)+IC/IR(`/quant/factors/bench` 异步)。
- **回测三重验证**(`labBacktest` `940`):暗色净值+Bootstrap 置信带 `equityBand`+绩效 `btMetrics`+三重验证卡 `btValidation`(CI/Walk-Forward/MC)+Walk-Forward 滚动窗口 `wfWindows`。精确 task 首次 done（含 409 接续）必须失效 backtest-runs 历史一次；running/failed/cancelled 不失效，不从通用任务列表捞结果。〔实现〕`/quant/backtest/runs`(zod)。
- **市场状态**(`labRegime` `992`):左 暗色 当前市场状态 `regimeNow`(label/sub/置信)+`regimeFactors` 6;右 风格因子近5日 `regimeStyles`("实证方向非预测");下 因子方向监测 `factorDirection`(因子/近1年/t值/IR/方向结论)。〔实现〕`/analytics/market/regime`。**(注:regime 归此页,非市场页)**

## 8. 个人设置 `/settings`（顶栏齿轮入口）
所有认证用户可达，含 **外观 + LLM Profile + 登录会话**。外观提供浅色/深色/跟随系统三态，默认浅色；只在本地持久化 allowlist 偏好，首屏在 React 挂载前解析，跨标签与系统变化收敛，不发业务请求。Profile 按 `CONTRACT-FINAL K-17` 提供 provider registry 约束下的创建/编辑、设默认、连通测试与确认删除；创建必须 API key/model，所有写请求显式 `confirm:true`，编辑留空 key 保留旧密钥，页面永不回显原 key、只显 mask。OFFICIAL provider/model 取 registry，CUSTOM 才开放 base URL。会话沿用 `/auth/sessions`。该 route 独立 lazy chunk，未进入设置时 profile/provider/session 均零请求；主题首屏基座不触发这些 API。

## 9. 运维 `/ops`(`.dc 1761–2184`,ADMIN-only)
整页 **7 tab**(`opsTabs` `:1765`)。**健康**(`:1772`,深色卡 `#0a0e14`)+ 数据源/同步/调度/通知/标的/审计 各 tab。〔实现〕端点:`/admin/ops/dashboard`、`/admin/data-sources/health`、`/scheduler/status`+`/runs`、`/notifications/*`、`/instruments`、`/admin/audit-logs`、`/admin/data-sync/*`。系统 Tushare 配置留在此 ADMIN 边界；个人 LLM Profile/登录会话移到 §8。极密集表 + 健康灯,无装饰。
〔FE-CONSUME-050〕页面保持纵向锚点与稳定占位；首屏仅挂载健康组，同步/调度/通知/标的/审计/示范/系统设置进入视口后各自挂载并独立请求，StageNav 滚动锚点不坍塌。同步策略的 `audit` 按 coverage snapshot 口径渲染并显生成陈旧度;无快照显「暂无审计快照」,刷新只走 `POST /admin/data-sync/coverage-snapshot/async` → `/tasks/{id}` 轮询,禁同步精确审计或假按钮。

## 跨端缺口登记
任何块的数据后端没有/口径不符 → `../backend/FRONTEND_BACKEND_HANDOFF.md` 写 `FE-HANDOFF-*`,**绝不前端伪造**。
**2026-07-21 状态销正**：旧 fidelity “5 缺口”中，影子账户入口/结果真链、`/analytics/market/breadth` 涨跌家数、回测内沪深300 `benchmark` 与账户因子归因均已有后端能力和前端消费，不再是 backlog。当前仅余组合容量一个条件型 defer：内部 TCA/容量内核已在，但须等 `BE-CAPACITY-ACTIVATION` 完成标定与公开契约裁定；此前保持诚实 `null`，不伪造。
