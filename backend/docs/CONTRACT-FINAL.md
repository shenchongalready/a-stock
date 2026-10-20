# CONTRACT-FINAL · 跨端契约终态(K-1~K-5)

> **定位**:前后端契约的**唯一权威**(2026-07-08 固化)。前端 zod schema 以本文为准;契约变更必须**先改本文**(架构师裁定)再动码,并在文末「变更登记」追加一行。
> 跨端不再维护平行 handoff 文档；未完成事项只在 [`TASKS.md`](TASKS.md) 唯一登记，本文只管公开契约形状与能力状态。
> 状态标注:【已上线/真核 PASS】=已有绑定 exact SHA 的实现与独立验证证据；【已实现·真核状态 UNKNOWN】=代码已在冻结来源中，但没有足够证据签真核 PASS；【目标契约】=尚未完成，必须在 `TASKS.md` 唯一登记。UNKNOWN 不得写成 PASS，也不自动授权新任务。

## K-1 候选池 CRUD 与列表【已上线,B-2】

```
GET /watchlist?stage=&source=&limit=&offset=
→ data = list[WatchlistRow](**不加 {items,total} 包裹**,保 ApiEnvelope[list[WatchlistRow]];AO-3 裁定)
WatchlistRow = { id, ts_code, stock_name, stage, source, source_ref_id, note, stage_changed_at, created_at }
stage/source 为过滤参数;limit/offset 仅裁剪;total 若需另开分页端点

POST /watchlist/batch   body { items: [{ ts_code, source, source_ref_id?, note? }] }
→ { created: n, skipped: [{ ts_code, reason }] }(幂等)

PATCH /watchlist/{id}   body { stage?: "ARCHIVED", note?: string }(仅允许归档与改备注)
```

- `stage` 枚举:`CANDIDATE | VERIFYING | VERIFIED | DECIDED | HOLDING | ARCHIVED`(服务端 forward-only)。
- `source` 枚举:`SCREENER | EVENT | THEME | MANUAL | TARGETED | POSITION_SYNC`。
  - `TARGETED`=A-3 定向新闻入池;`POSITION_SYNC`=池外持仓自动建行(承载越池语义);**source 终身不改写**。

## K-2 状态流转【已上线,B-4】

- stage 全部**服务端事件驱动**回写:研判 enqueue→VERIFYING、完成→VERIFIED(失败不回退)、采纳建卡→DECIDED、流水建仓→HOLDING、**清仓即归档→ARCHIVED**(uq 释放,复活=再入池新 CANDIDATE 行,旧行保留)。**（2026-07-10·BZ-12 文案对齐实现:实现为「清仓即归档」·非「清仓+复盘」·`watchlist_stage_service` 清仓事件直接置 ARCHIVED）**
- v1 只暴露当前态 + `stage_changed_at`;流转历史后置。前端只读展示,不提供改 stage 的通用入口(归档除外,见 K-1 PATCH)。

## K-3 待办分组查询【已上线,B-3;FE-3 已切】

```
GET /action-queue?group_by=lifecycle
→ { groups: [{ key: "VERIFY"|"REPORT"|"EVENT"|"REVIEW"|"ALERT", count, top: [ActionItem × 3] }] }
ActionItem = { id, ts_code, stock_name, source_type, action, priority, payload, due_at, created_at }

POST /action-queue/{id}/ack     POST /action-queue/{id}/resolve
```

- 分组映射:VERIFY=候选池 CANDIDATE 计数(**虚拟组**,来自 watchlist,伪 ActionItem 带 `actionable:false`);REPORT=REPORT_DONE(个股研判白名单);EVENT=EVENT_HIT;REVIEW=REVIEW_DUE(REVIEW_EXPIRED/T1/T3/T5/STOP 各一行);ALERT=存量预警。
- EVENT_HIT priority 静态映射:高/中/低 → 50/100/150;幂等键 `(user_id, source_type, source_id)`。

## K-4 映射可见性【已上线,B-K4·2026-07-08(代码 + ACTIVE 真服务·合 `0366f91`)】

```
GET /analytics/stocks/{ts_code}/chain-mappings
→ { items: [{ mapping_id, topic, node, relation_type, relation_strength,
              status, validation_stats: { sample_n, hit_ratio, t_stat, horizon?: "T+1"|"T+3" } | null,
              evidence_refs: [{ kind, ref_id, title?, url?, snippet?, confidence_tier?, observed_at? }] }] }

/events/chains 响应内 impact 条目增补 { mapping_id?, mapping_confidence? }
```

- **`evidence_refs.kind` 枚举(实现真相,取代草案 `qa/filing/report/concept/news`)**:
  `investor_qa`(互动易公司确认,档 0.8)| `ir_record`(投资者关系活动记录表确认,0.8)| `announcement_mention`(公告提及,0.65)| `news_cooccur`(新闻共现累积 ≥5,0.6)| `corporate_action_successor`(公司行动继承·并购/更名后继承标的·结构性确定关系·档见实现)。存储 schema=`[{kind, ref_id, url, snippet, confidence_tier, observed_at}]`(`mapping_evidence_service.EVIDENCE_REF_KEYS`)。**（2026-07-10 补登·P-13 实测 ACTIVE 出 `corporate_action_successor`[军工:主机:600372.SH]·`concept_board` 实测 0 未落契约；前端 zod 枚举同步补此值）**
- `validation_stats` 响应为**投影**:源 JSONB 形状 `{T+1:{n,mean_ret,t,consistency,verdict,...},T+3:{...},verdict_overall}`;投影字段 `sample_n←n`、`hit_ratio←consistency`、`t_stat←t`(**主 horizon=T+1·缺则 T+3 fallback**),并带 `horizon: "T+1"|"T+3"` 标明实际取哪个窗口(**防静默 fallback 致 t_stat/hit_ratio 语义漂移·前端据此标注**;全缺则 `validation_stats=null`、无 horizon);实现时如需调整投影名,先改本文。
- **可见性纪律**:仅 `status='ACTIVE'` 映射可见;PROPOSED(影子验证)/DEMOTED/ARCHIVED 一律不出前端(C-0f 泄露红线)。
- 消费档位:`relation_strength ≥0.8` direct / `≥0.6` secondary(`_mapping_impact_level`)。
- **关联查询表=canonical `event_stock_impacts`**(AO-1 废止·非 `event_a_share_impacts`):`mapping_confidence` 为现成列;`mapping_id` 由 `impact_path`+`metadata` 补齐(`metadata.mapping_status` C-0f 泄露修复已在此表用着)。依据=013 schema + 070 DROP 死表 + `impacts.py:245/270` 写口+B-3 扇出实证。

## K-5 新闻与赛道要点【终态=降级方案,已裁定;新闻过滤已可用,digest 挂盘前简报】

- **原「定向新闻流」独立契约取消**,降级为通用过滤:`GET /news?ts_code=&match_method=targeted_fetch`(仅新增过滤参数,不加 GIN)。
- provenance 进 `metadata.channels`(链接合并规则:channels 恒记、confidence 取 GREATEST、match_method 跟最高档)。
- **前端徽标改按关联强度档**(取代「定向」徽标):`confidence ≥0.9` 确定关联 / `≥0.85` 提及关联。
- **行级强度档数据源 = `NewsRow.matched_stocks[]`**(已在契约·数据层 `list_news_by_stock_links`/`list_news_articles` 已填):inner shape 钉死 `{ts_code, name, relation_type, match_method, confidence}`。**`matched_stocks` 恒为数组**——无链 = **空数组 `[]`**(非 null、非缺字段)→ **FE zod `.array()` 非 `.array().optional()`**。前端取当前 `ts_code` 的条目按 `confidence` 套上面两档;同一 `(news, ts_code)` 可有多条不同 `relation_type` 链(uq `news_id,ts_code,relation_type`)→ 取该 ts_code 下 **max confidence**。**覆盖不变式**:凡 news 有 stock links,**任何 `/news` 查询路径**(含 `?match_method=` 定向过滤 / theme 过滤)均投 `matched_stocks`(补 `match_method`/theme/空表 fallback 三路径投影缺口·见 BACKEND-MASTER `NEWS-LINK-CONFIDENCE-PROJECT-001`)。`match_method` 过滤只 gate 哪些 news 出现、不裁剪 matched_stocks(仍列该 news 全部链)。
- 盘前简报 `GET /reports/premarket/latest` 响应 `sector_digests` + `sector_digests_meta`（观测性维 O-A degraded 投影·2026-07-14）+ **覆盖重构 SECTOR-DIGEST-COVERAGE（2026-07-15·把「不伪造」装进覆盖率）**：
  - **`sector_digests: [{ sector, status, reason?, points: [{ text, cites: [news_id] }] }]`**——★**每个结构赛道恒有一条、必带 `status`·`points` 可空数组**（不再是「有观点才出现」）。`status` 五态：`ready`（有 points·真有观点）/ `no_actionable_signal`（达标但模型诚实弃权·`points:[]`·science/space 那类·**abstain 造不了假**）/ `insufficient_news`（未达新闻门槛）/ `llm_omitted`（模型未返该赛道·补问后仍缺·**我方质量哨兵**）/ `invalid_citations`（cites 硬门 fail → 转此状态·**赛道不凭空消失**）。`reason` 可选（补充说明）。
  - **`sector_digests_meta`** 增：`{ degraded, degrade_reasons,` **`structural_coverage: {covered, total}`（代码保·恒 12/12）, `evidence_backed_coverage: {covered, total}`（= `ready` 数·模型保·不设 100% 硬目标·随真实报告变）, `llm_omitted: <count>`（>0 = 模型质量哨兵·持续偏高触发收紧输入/换模型）`} }`。
  - **禁 prompt「必须输出 12 赛道」逼补造**（DE-FAB 教训）；地基不对称：**信任模型放弃、审查模型断言（cite 硬门保留但丢弃转状态）**。premarket 报告恒有 `sector_digests_meta`（端点 setdefault）；非 premarket 不背此键。**FE 渲染见 FE-HANDOFF-047**（★不得沿用「空则隐藏」老逻辑·否则结构覆盖对用户不可见=后端白做）。
- 盘前 latest 选择与过期态（BE-HANDOFF-041·2026-07-22）：
  - **选择**：以显式 `Asia/Shanghai` 自然日判断“当天”；aware `generated_at` 转上海，naive 按历史上海墙钟。上海当天个人报告最高优先；否则比较最新 eligible 个人历史与最新非 RETRACTED 系统报告的规范化 `generated_at`，更新者胜；同一瞬时刻固定 user 胜 system，有效时间胜缺失/非法时间，两边均缺失/非法仍固定 user。系统候选自身按 `generated_at DESC,id DESC`。两边都缺才 404，`scope:"user"|"system"` 保持。
  - **additive 字段**：`freshness:{status:"fresh"|"stale"|"unknown",report_date:string|null,stale_days:number|null}`。`report_date` 优先合法 `report_dates.report_date`，否则为 `generated_at` 上海日期；等于上海今日=`fresh,0`，早于今日=`stale,自然日差`，未来/缺失/非法=`unknown,null`。旧报告仍返回，不得补造今日日期或伪装 fresh；前端只消费该状态，不另设第二套过期阈值。

## K-6 确认执行·仅模拟【✅ 已上线·2026-07-11·合 `e54f0cc` + 红线真 HTTP 门 PASS·可联调·FE-HANDOFF-042】

- **端点**:`POST /trade-plans/{id}/confirm`。**请求**:`{ simulate: true, execute: false, price, stop_loss_price, take_profit_price }`(price/stop/target = 用户弹窗可改的委托价/止损/目标)。
- **★安全红线(焊后端·非靠前端自律)**:`simulate:true` 唯一合法;**`execute:true` → 400 拒**;响应**恒 `simulated: true`**。本终端投研非券商、无 broker 集成、**后端绝不真实下单**——真实成交走用户券商侧 + 既有 `POST /trade-plans/{id}/link-trade`(记已成交)。
- **响应四组**:
  - **A 结果标记**:`simulated`(恒 true·红线回显)· `verdict`:`"ok"|"warn"|"block"`(从 checks 聚合:任一 fail→block、任一 warn→warn、否则 ok;block 时前端禁写入或强二次确认)。
  - **B 校验 `checks[]`**:`{ key, label, status:"pass"|"warn"|"fail", message }`——`plan_completeness`(委托价/止损/目标齐全 + 方向明确)· `symbol_tradable`(复用选股剔除口径:停牌/ST/退市/次新/低流动)· `price_sanity`(委托价 vs 现价偏离度 + 止损<委托价<目标方向合理性 按 direction)· `risk_control`(持仓集中度/单票上限·**后端有则返·无则略**)。
  - **C 标的上下文**:`ts_code / name / last_price / pct_chg`(**后端权威值**·前端 QuoteCenter 现价仅参考)。
  - **D 预估 `preview`**:`est_qty`(plan 带则用·否则按口径估·否则 null)· `est_cost`· `est_fees`(佣金+印花税估·**后端有费率模型则返·无则 null**)· `position_impact:{ before_weight, after_weight, cash_used }`(执行后该票组合权重变化+现金占用·从 account_positions+净值算)· `risk_reward:{ potential_gain, potential_loss, rr_ratio }`(price/stop/target/qty 纯算)。
- **不含**(投研非撮合):成交概率/滑点/市场冲击/撮合深度。行情展示字段仍可在拿不到时返 null；但**确认可执行性的硬事实不得 fail-open**：可交易性未知、账户不存在、现金未知/不足、T+1 可卖量未知/不足均形成 `status:"fail"`，聚合 `verdict:"block"`，不得省略 check、不得把超卖静默钳到 0。
- **四方向终态矩阵（2026-07-19）**：`BUY/ADD`=增加多头暴露，使用 `can_enter`、佣金不含印花税、价格关系 `stop < price < target`、需要足额现金；`SELL/REDUCE`=减少多头暴露，使用 `can_exit`、佣金+卖出印花税、价格关系 `target < price < stop`、需要足额 T+1 `available_quantity`。`checks[]` additive 允许 `account_capacity`；旧 envelope、字段和 `ok|warn|block` 枚举不变。

## K-23 决策计划—成交—复盘语义终态【已实现·真核 PASS·证据 `c79064ec1bf91518578efd842e73e12f2da3c998`】

- **状态机**：创建只允许 `DRAFT|ACTIVE`。人工 PATCH 只允许 `DRAFT→ACTIVE|ABANDONED`、`ACTIVE→QUEUED|EXPIRED|ABANDONED`、`QUEUED→EXPIRED|ABANDONED`；`FILLED|EXPIRED|ABANDONED` 为终态，不允许任意回退或人工伪造 `FILLED`。部分成交不新增公开状态，保持 `QUEUED`；累计成交量达到计划量才由成交关联写口进入 `FILLED`。计划量缺失时首笔合法成交视为完成，保持旧卡兼容。
- **成交关联模型**：新增内部 `trade_plan_fills`，一笔 `account_trade` 最多归属一个计划；同一 `(plan, trade)` 重试幂等，跨计划复用同一 trade 拒绝。关联必须同属主、同账户（计划账户为空时只允许首笔合法成交原子认领）、同标的、方向同组（`BUY/ADD↔BUY`、`SELL/REDUCE↔SELL`）、成交 ACTIVE、数量为正，且成交日不得早于计划创建业务日或晚于 `valid_until`。`linked_trade_id` 保留为最新一笔兼容字段；additive `filled_shares/fill_count` 与加权 `filled_price` 表示累计结果。
- **三类数值禁止混义**：`realized_pnl/realized_pnl_ratio` 仅表示账户账本真实已实现盈亏，由账户 replay 对已关联成交求和；T+N 判断质量写新 `simulated_pnl/simulated_return_ratio`；`evaluated_at` 仅表示最新一次成功 T+N 评估时间。link/expiry 均不得写 `evaluated_at`，T+N 评估不得覆盖真实 realized 字段。
- **历史升级安全门**：108 前旧代码的 link 与 T+N 都曾写 `evaluated_at`，该字段本身不是历史值来源证明。迁移只能自动搬运“无 legacy link 且已评估”的模拟行；“legacy link + evaluated_at”必须写前 fail-loud，禁止猜测当前 `realized_*` 是账本 actual 还是被 T+N 覆盖的 simulated。
- **到期与补偿**：过期扫描覆盖 `ACTIVE|QUEUED`，先以 CAS 转 `EXPIRED`；`FILLED` 只产复盘不改状态。若 action enqueue 失败，下轮必须能从 `EXPIRED/FILLED + REVIEW_EXPIRED 缺失` 补偿重试，禁止“状态已过期但待办永久丢失”。
- **报告继承**：来源 `report_documents.subject_ts_code` 有值时必须与计划标的一致；不一致固定拒绝，不允许继承跨标的 citations/confidence。来源无单股 subject 的组合/宏观报告保持可用。显式 `confidence=0` 和 account/portfolio 的 None-coalesce 既有语义必须保留。
- **复盘口径四方向**：T+N 收益方向系数 `BUY/ADD=+1`、`SELL/REDUCE=-1`；止损/止盈触发 `BUY/ADD: low≤stop, high≥target`，`SELL/REDUCE: high≥stop, low≤target`。公开端点和 envelope 不破坏；新增累计/模拟字段均为 additive。

## K-7 Lab 因子验证读写分离【已实现·真核状态 UNKNOWN·源提交 `6fb7887d3cf90a0d793d6f0a0d70b210fe5e114e`】

```
GET /quant/factors/{factor_id}/validation
    ?horizon_days=20&window_days=365&quantiles=5&min_samples_per_date=20
→ data = {
    factor, available,
    points: [{ date, ic }],
    stats: { ic_mean, rank_ic_mean, top_bottom_spread, ir, win_rate, sample_size },
    query_version, data_latest_date,
    horizon_days, window_days, quantiles, min_samples_per_date
  }

POST /quant/factors/bench
body = { factor_ids[], ts_codes?, start_date?, end_date?, horizon_days?, window_days?,
         quantiles?, min_samples_per_date?, max_symbols?, validation_only=true, ... }
→ data = { task, dispatch }  // 异步；后续 GET /tasks/{task.id}
```

- **GET 为纯读硬契约**:只读 `factor_validation_daily_stats`，恒不现场计算、不 enqueue task、不写 snapshot/stats；无存量行返 `available=false, points=[]`，不以 POST 补算。
- **POST 为显式执行口**:`validation_only` 默认 **true**；只有调用方显式传 `false` 才允许写 `ts_factor_snapshots`，validation stats 仍按既有口径写入。
- **服务端幂等**:canonical key 覆盖 factor 集、起止/滚动窗口、全部计算参数、`validation_only`、数据共同完整日及 `query_version`；相同输入返既有 task，不新建/重派。请求体旧 `idempotency_key` 可继续传，但不能覆盖或绕过 server canonical identity。
- **single-flight**:同 factor + 起止窗口 + horizon/window 同时只运行一份；Redis NX in-flight 标记冲突且非同 canonical 输入时返 `409 {"detail":"factor bench already running for the same factor/window"}`。worker `finally` 释放，异常退出靠 task timeout+300s TTL 自愈；Redis 不可用时 fail-open，仍由 PostgreSQL task canonical key 兜幂等。

## K-8 异步任务跨时间槽 single-flight【已实现·真核 PASS·证据 `d71f042079f27ea5708a6c253197d97283fae32b`】

- 首批启用范围：新闻三类（`news.incremental_sync/news.event_ingest/report.event_driven`）、`market.incremental_sync`、按目标交易日的全局 pipeline（`market.research_snapshot_pipeline/event.postmarket_pipeline`）、单股任务（`factor.snapshot_refresh/report.stock_analysis`）。并发资源键不含 scheduler 时间槽，故跨槽重叠会合并。
- 同一 concurrency resource 已有 `queued/running` 任务时：**canonical 参数相同**→复用既有 task，调度器返回 `queued=false, skipped=true, reason="single_flight_active", existing_task_id=<id>`，用户 API 沿既有成功响应 shape 返回该 task 且不重派；**canonical 参数不同**→`409 {"detail":"task already running with different parameters: <task_type> existing_task_id=<id>"}`。
- `409` 是活跃冲突，不是服务故障；前端不得自动重试风暴，应提示已有任务运行中并继续轮询 `existing_task_id`（若调用端成功复用，则直接使用响应内 `task.id`）。任务进入 terminal 状态后资源键释放，可正常再次执行。

## K-9 账户核算守恒【已实现·真核 PASS·证据 `864ab0139b5aeaafed272ba0a69a21e746860328`】

```
POST /investment-accounts/{account_id}/trades
body.amount?: number  // 毛成交额；缺省派生为 price * quantity

GET /analytics/portfolio/overview?account_id=
→ data.cash_flow_summary = {
    count,
    by_type: Record<"DEPOSIT"|"WITHDRAWAL"|"TRANSFER_IN"|"TRANSFER_OUT"|
                    "DIVIDEND"|"INTEREST"|"FEE"|"TAX"|"OTHER", number>,
    inflow, outflow, net,
    manual_cash_balance,
    trade_cash_delta,
    current_cash
  }
```

- `amount` 显式值必须非负，且与 `price * quantity` 的相对偏差不超过 `ACCOUNT_TRADE_AMOUNT_TOLERANCE_RATIO`（默认 `0.005`）；边界包含，缺省时后端派生。超差返回 `422 detail={code:"TRADE_AMOUNT_MISMATCH",amount,expected_amount,tolerance_ratio,...}`；负数由请求校验或服务门返回 422。
- 卖出数量超过当前 `available_quantity` 时整笔拒绝，不钳位、不落成交，返回 `422 detail={code:"INSUFFICIENT_AVAILABLE_QUANTITY",requested_quantity,available_quantity,...}`。
- `cash_flow_summary.by_type` 仅聚合 `account_cash_flows` 的人工流水，值为统一方向后的带符号金额；`inflow >= 0`、`outflow <= 0`、`net = manual_cash_balance = inflow + outflow`。中文/英文类型映射同一 canonical 枚举（例如 `出金`/`WITHDRAWAL` 均为负）。
- 交易现金不写入人工流水：`trade_cash_delta = Σ(BUY: -(amount+fee+tax), SELL: amount-fee-tax)`；`current_cash = manual_cash_balance + trade_cash_delta`，与顶层 `current_cash` 同义。前端不得把 trade delta 再次扣加。

## K-10 Tushare 单位口径与 AUM 诚实降级【已实现·真核 PASS·证据 `e2b8e5078fde2b27a970417eaeb575b7d8b46e92`】

- `GET /quote/fund-flow/{ts_code}` 的 `points[].main_net/small_net/medium_net/big_net/super_big_net/buy_lg_amount/sell_lg_amount/buy_elg_amount/sell_elg_amount/net_mf_amount`、`latest` 同名字段及 `main_net_sum/summary` 金额字段统一为 **CNY 元**。Tushare `moneyflow` 原始万元值在入库边界转元；东财本来就是元，不二次换算。切换须与存量回填同一维护窗口完成，禁止新旧单位混存。
- `GET /analytics/portfolio/rebalance` additive 增 `degraded: bool=false`、`degrade_reasons: string[]=[]`。TCA 必须按真实账户总资产 AUM（元）计算；AUM 不可得时禁止静默用 `1.0`，返回 `degraded=true` 且 `degrade_reasons` 含固定原因 `"AUM 不可得"`，TCA/容量不造值，其他可用优化结果仍可展示。
- 因子市场输入的 Tushare `daily.amount`（千元）/`vol`（手）统一在消费边界换算；派生 VWAP 单位恒为 **元/股**。修复后的 Zoo 验证统计标 `query_version="alpha_zoo_v2_unitfix"`；它修正了 amount/vol 单位，历史 `alpha_zoo_v2_qfq` 值口径不同，前端不得直接做连续同比或无标注拼接。

## K-11 公开任务行 payload 隔离【已上线·BE-HANDOFF-026-R2·`e9729d1`】

- `GET /tasks`、`GET /tasks/{task_id}`、`POST /tasks/{task_id}/cancel` 返回的 `TaskRunRow` 保留 `payload` 字段，值固定为 `null`；普通用户与 admin 同形。`task_type/result/current_stage/progress/error_*` 等其余字段语义不变。
- 这是 HTTP 出口投影，不改 `task_runs.payload`：数据库与 worker handler 仍使用完整执行输入。公开端不得以字段黑名单、路径正则或按 task type 猜测安全字段替代默认拒绝。
- 前端不得依赖任务 payload 复原请求；展示与轮询只使用任务顶层状态、进度、结果及安全错误摘要。

## K-12 报告撤回 tombstone【已上线·FE-FUNC-AUDIT-008 复核】

```
GET /reports/{report_documents.id}
→ ACTIVE/READY: ReportDetail.content_markdown = string
→ RETRACTED:    ReportDetail = {
     status: "RETRACTED",
     content_markdown: null,
     file_path: null,
     sections: [], citations: [], missing_sections: [],
     confidence: null, model: null,
     retracted_at: string|null,
     retracted_reason: string|null,
     ...其余属主可见治理元数据
   }
```

- RETRACTED 是合法 **200 tombstone**，不是损坏响应或 404；列表默认仍排除 RETRACTED，但列表响应后、详情读取前发生撤回时，详情必须返回上形治理态。
- tombstone 严禁恢复或泄露正文、文件路径、段落与引用。前端必须显式显示“报告已撤回”及可用原因/时间，禁止把它降成网络错误；个股采纳 CTA 在此态必须隐藏或禁用。
- 后端 `ReportDetail`/OpenAPI 声明须与运行时一致：`content_markdown: str | None`，并显式声明 `retracted_at/retracted_reason`。声明漂移并入 `BE-HANDOFF-031`，不阻塞前端消费已经上线的真实 200 契约。

## K-13 决策卡分页信封【已上线·FE-FUNC-AUDIT-008 复核】

```
GET /trade-plans?status=&ts_code=&portfolio_id=&limit=50&offset=0
→ data = {
     rows: TradePlan[],
     total: number,
     limit: number,
     offset: number
   }
```

- `limit` 范围 `1..200`、默认 50；`offset >= 0`。过滤只接受单值 `status/ts_code/portfolio_id`，排序固定 `id DESC`，`total` 为同一用户与同一过滤条件下的总数。
- 前端不得再用通用 list unwrap 丢弃 `total/limit/offset`；决策中心分页与状态筛选进入 URL，摘要计数取 `total`，Today 只取所需前 N 行。页/筛选切换必须把 AbortSignal 传到底层请求。
- 当前服务运行时已返回 `rows/total/limit/offset`；后端 `TradePlanListResponse.items` 是声明漂移，随 K-32 `BE-HANDOFF-031` 校正，运行时 JSON 不变。

## K-14 报告列表首条详情 opt-in 合包【后端运行时真核 PASS·前端待消费】

```
GET /reports?include_first_detail=false
→ data: ReportRow[]  # 默认请求与逐字段序列化完全不变

GET /reports?include_first_detail=true
→ data: [
     { ...ReportRow, initial_detail: ReportDetail },  # 仅首行可有，且两者 id 相同
     ...ReportRow[]                                   # 后续行无该字段
   ]
```

- `include_first_detail` 为 additive 布尔参数，默认 `false`。默认径的请求、过滤、排序、响应信封、`ReportRow` 字段与序列化必须逐字段兼容；基础 `ReportRow` 不新增也不普遍序列化 `initial_detail:null`。
- `true` 时 `data` 仍为列表；空列表不返回详情，非空列表最多仅第一行附 `initial_detail`，不得给全部列表行携带正文。首条详情必须以服务端排序后的首行 `report_documents.id` 复用既有属主隔离详情读取，禁止客户端另传详情 ID。
- `user/account/status/report_type/ts_code` 过滤、默认排除 RETRACTED 及 `generated_at DESC,id DESC` 排序保持不变。显式查询 RETRACTED 时可附 K-12 的合法 200 tombstone；列表与详情间发生删除或属主变化而详情读取返回空时，省略 `initial_detail`，不得旁路所有权或恢复污染正文。
- 查询预算固定为默认径 1 次、`true` 空列表 1 次、`true` 非空列表 2 次，与 `limit` 无关；最多读取一条额外详情，禁止逐行 N+1，也禁止把所有正文 JOIN 后再丢弃。响应模型/OpenAPI 应使用独立 opt-in 行形态，且不得通过继承把 `initial_detail` 递归带入 `ReportDetail`。

## K-15 预警规则分页信封【运行时已上线·FE-FUNC-AUDIT-009 复核】

```
GET /alert-rules?status=&ts_code=&portfolio_id=&limit=50&offset=0
→ data = {
     rows: AlertRule[],
     total: number,
     limit: number,
     offset: number,
     price_basis: string
   }
```

- `limit` 范围 `1..500`、默认 50；`offset >= 0`。`total` 必须与同一用户、同一过滤条件一致，排序固定 `id DESC`。每行继续带既有 `price_basis/evaluation_status` 投影，顶层 `price_basis` 不被前端丢弃。
- 前端必须 strict parse 分页信封，规则表固定每页 50 并把页码写入 URL；不得用通用 list unwrap 把 `total/limit/offset` 丢掉。摘要不得把当前页 `rows.length` 或当前页 TRIGGERED 数冒充全局；全局规则量取 `total`，局部统计必须明确标“本页”。切页 AbortSignal 透传，旧响应不得覆盖新页。
- 当前服务运行时已返回上形；后端 `AlertRuleListResponse.items` 是声明漂移，随 K-32 `BE-HANDOFF-031` 校正，运行时 JSON 不变。

## K-16 成本价预警账户绑定 + Action Queue 终态单调【运行时上线·K-31 真核 PASS】

- `DROP_BELOW_COST_PCT` 的成本基准必须来自规则显式 `account_id`；创建该类型时 `account_id` 必填并校验属主，PATCH additive 支持绑定/改绑当前用户账户。存量 `account_id=null` 不得跨账户挑“最近持仓”计算或触发，应返回明确配置缺失证据并保持不命中。其他规则不因本条被强制账户化。
- action queue 合法迁移固定为 `PENDING→ACKED|DONE|DISMISSED`、`ACKED→DONE|DISMISSED`；`DONE/DISMISSED` 为不可逆终态。相同动作重放幂等并返回当前行，不同终态竞争或终态后 ACK 固定 `409`，`detail={code:"ACTION_QUEUE_STATE_CONFLICT",action_id,current_status,requested_status}`。不存在或非属主固定 `404`且不泄漏行是否存在。后端必须以同一属主条件 UPDATE/CAS 保证；只有真实迁移才能首次写 `acked_at|resolved_at` 并更新 `updated_at`，幂等重放或冲突不得刷新任何时间戳。前端仍须按 action id 同步 single-flight，但不得把前端锁当一致性边界。

## K-17 个人 LLM Profile 生命周期【运行时上线·前端完整消费真核 PASS】

```
GET  /config/llm/providers
GET  /config/llm/profiles
POST /config/llm/profiles
PUT  /config/llm/profiles/{id}
POST /config/llm/profiles/{id}/default
POST /config/llm/profiles/{id}/test
DELETE /config/llm/profiles/{id}?confirm=true&confirm_text=<profile name>
```

- 全部为当前认证用户的个人配置与属主隔离端点，不是 ADMIN-only 运维配置。provider registry 返回 `Record<provider,{label,base_url,models,default_model}>`；profile 公共行含 `id,user_id,name,provider,provider_kind,base_url,model,enabled,is_default,timeout_seconds,max_retries,tested_at,test_status,test_error,has_api_key,api_key_mask,created_at,updated_at`。
- POST/PUT 请求形固定为 `{name,provider,provider_kind:"OFFICIAL"|"CUSTOM",base_url?,api_key?,model?,enabled,is_default,timeout_seconds:5..300,max_retries:0..5,confirm:true}`。创建必须提供可用 API key 与 model；更新省略/留空 `api_key` 表示保留既有密钥，不能清空后假装成功。UI 必须用 provider registry 约束官方 provider/model，CUSTOM 才开放自定义 base URL。
- 原始 API key 只允许从密码输入提交，服务端响应只回 `has_api_key/api_key_mask`；前端 state 持久化、DOM、toast、日志、fixture 与截图严禁回显原 key。测试动作可消耗少量额度并显式告知；设默认不越属主；删除要求 `confirm=true` 且 `confirm_text` 精确等于 profile name。

## K-18 资金流完整度与分时日期归属【已实现·真核 PASS·证据 `47f2bc4cbf518ba053ded5f30fe62f66429cf540`】

- `GET /quote/fund-flow/{ts_code}` 及其内部历史资金流消费继续使用 **CNY 元**，字段名与响应 shape 不变。任一金额源字段缺失时保持 `null`：`net_mf_amount` 仅可在大单/超大单买卖四项全部存在时推导；任一买卖净额仅在买、卖两侧均存在时推导。合法真零仍是 `0`，不得与缺失混淆。
- `summary.count/avg/positive_rate/latest/top_*` 只消费 `main_net != null` 的有效点；缺失点不得作为 0 参与样本、均值、正流入率、事件阈值或新闻信号。响应含不完整点或请求交易日缺口时，现有 `source_quality` 返回 `"partial"` 且 `errors` 非空；不新增字段、不把 partial 冒充 primary/cached-success。
- 历史缓存命中必须覆盖本次实际请求集合：显式日期窗按 `trade_calendar.is_open=1` 的日期集合（再应用 `limit`）判定；无完整日期窗时不得因“有一行”直接宣称完整。缓存不全须补取并按 `trade_date` 合并，补后仍缺则诚实 partial；完整缓存仍可零上游调用。覆盖判定只允许一条有界日历查询，禁止逐日/N+1。
- `GET /quote/intraday/{ts_code}` 的 shape 不变，但 `trade_date` 必须是 `today_points` 所属的已知日期，`prev_trade_date` 必须严格早于它且对应 `previous_points`。只有时分、没有来源日期的分钟点不得套用另一请求的 K 线日期；多源候选按“最新有日期候选”选当日，同日再按既有质量优先级选点，随后重新计算前一交易日与昨收。
- 分时响应 `fetched_at` 保持既有无 offset、秒级 ISO 字符串 shape，但语义固定为 `Asia/Shanghai` 墙钟；不得使用进程本地 naive now，部署进程的 `TZ` 不得改变该字段或完整业务响应。

## K-19 合成市场新闻的来源时间【已实现·真核 PASS·证据 `95821a79de1a6980968e6658158d718bebb4ed8b` 所在终态；登记提交 `bbd1fae8fe678887065109ff4ec0d7a7dfc77805`】

- `/news` 及事件消费链的字段 shape、排序与过滤不变；由融资融券、股东人数、分红与行业资金流合成的 `NewsItem`，其标题日期与 `published_at` 必须表示该条观测的源数据日期，不得表示 worker 执行、抓取或重跑日期。
- 源日期按各数据自身字段取值：融资融券=`trade_date`，股东人数=`end_date`，分红=`ex_dividend_date` 优先、缺失时回退 `report_date`，行业资金流=`fetched_at`。源日期缺失或非法时跳过该条，禁止以 `now/today` 补造。
- 行业资金流 `source_quality="stale_cache"|"unavailable"` 不得进入合成新闻/事件链；历史缓存可以服务显式历史查询，但不得重新包装成“今日市场信号”。相同源快照跨执行日重跑，标题、`published_at` 与幂等身份必须稳定。

## K-20 显式零值保留【已实现·真核 PASS·证据 `95821a79de1a6980968e6658158d718bebb4ed8b` 所在终态；登记提交 `bbd1fae8fe678887065109ff4ec0d7a7dfc77805`】

- 数值字段 fallback 只允许在值为 `null/None` 时发生；合法数值 `0` 不得通过 truthiness 被默认值覆盖。该原则本批锁定于：trade plan `confidence`、alert rule `cooldown_seconds`、market regime `up_ratio` 与事件影响 `final_confidence`。
- 创建 trade plan 时，显式 `confidence=0` 优先于来源报告置信度；省略/`null` 才继承。创建 alert rule 时，显式 `cooldown_seconds=0` 必须保存 0；省略/`null` 才使用 3600。
- `up_ratio=0` 与 `final_confidence=0` 均参与真实业务计算；未知值保持未知并走既有缺失分支，不得分别伪造为 0/1 或默认置信度。端点字段、成功信封与状态码均不变。

## K-21 报告双表身份与状态终态【已实现·真核 PASS·证据 `cb6ff9fcbf8063948ae51de9943f9d9504bdcda8`】

- 对外报告 ID、列表/详情/撤回 tombstone、`include_first_detail` 与状态码均不变。`report_documents` 是用户公开报告身份、属主读面与可变状态的权威；`reports` 是生成/业务键 ledger，并且是 `user_id IS NULL` 系统报告的唯一存储。
- 由系统生成的用户报告必须同时拥有一条 `reports` 与一条以 `legacy_report_id` 链接的 `report_documents`，创建与用户状态变更均须同事务、不可半成功。用户公开 ID 继续取 document id，内部/兼容字段继续保留 legacy report id；系统报告严禁写入用户 document 列表。
- `legacy_report_id IS NULL` 的纯 document 是合法历史/外部报告，只由 document 管理，不补造 report。已声明 linked 的 document 若对应 report 缺失，写状态必须失败并回滚，禁止返回成功后继续扩大漂移。RETRACTED 仍为 200 tombstone，默认列表仍排除，ARCHIVED/RETRACTED 的 linked 两表状态必须一致。

## K-22 事件报告的时间与批次范围【已实现·真核 PASS·证据 `cb6ff9fcbf8063948ae51de9943f9d9504bdcda8`】

- 事件驱动报告中的“本轮”正文只允许读取本轮 extractor 返回的 event IDs 所属、且按既有用户可见规则过滤后的 impacts；不得拿全局最新 impacts 填充本轮报告。空 event IDs 必须产生诚实空态，不能回退全局历史。
- 个股分析报告中的“过去 7 天事件”以该报告价格上下文的 `latest_trade_date` 为 as-of，只含该日与此前 6 个自然日，且排除 as-of 次日及更晚事件。缺失合法行情日时以 `Asia/Shanghai` 当日作 fallback，不得随进程 `TZ` 改变。
- 两项均只收窄内容集合，不新增/删除外部字段，不改变置信度排序、PROPOSED 隔离、报告响应 shape 或 HTTP 状态码；数据库过滤必须发生在 LIMIT 之前并保持批量查询、禁止 N+1。

## K-24 父任务终态、派发恢复与回测完整性【已上线·合批真核 PASS·2026-07-20】

- 聚合/流水线任务的 `succeeded` 表示其声明的必需子步骤全部成功；子 handler 异常、缺失、明确失败或 partial/unavailable 结果不得由父任务包装成成功。依赖 pipeline 遇失败停止，独立 catch-up/backfill 可继续其余 action，但只要 `failed_count>0`，父任务终态必须为 `failed`；取消仍为 `cancelled`。公开 TaskRun 字段、状态枚举、`payload=null` 与安全错误摘要契约不变。
- `idempotency_key` 的终态复用仍是默认。唯一自动恢复例外是“broker 派发失败且从未开始执行”的同一 canonical 请求：后端可原子复位并复派同一 task id；已执行过、业务失败、成功或取消任务不得自动复活。并发恢复至多产生一次派发，不新增重复 task 行。
- 固定权重组合回测不得把某标的晚开始前的缺失权重或首次出现算成收益。输出曲线从所有正权重标的共同可计算日开始，首点净值为 1.0；晚开始/缺失必须在现有 coverage 中诚实标 partial/no-data，共同起点后的缺 bar 以上一有效复权净值持有处理。
- A 股执行回测的结束平仓与普通卖出同样受 T+1、有效价格与跌停约束。无合规下一交易日时保留 open position，不得伪造闭合交易、退出日期、卖出费税或胜负；外部 curve/trades/execution/summary shape 保持兼容。

## K-25 待办最终一致性与回测净统计【已实现·真核 PASS·证据 `3f0e58e579a3caf891bd5d881a6d5310c6a04cbc`】

- `REPORT_DONE`/`EVENT_HIT` 的即时生产仍为报告或事件影响提交后的 best-effort 副作用；其失败不得回滚已经提交的报告/影响，但系统必须以已提交事实做有界、幂等补偿。补偿只创建缺失 `(user_id,source_type,source_id)`，不得覆盖既有 action；系统/失败/撤回报告、无关用户与超过 7 日的事件影响不进入补偿。
- 报告/事件/action 的公开字段、状态和 HTTP 契约不变。重复或并发补偿至多产生每个用户×来源一条 action；补偿 SQL 失败必须显式令该次调度失败，不能以零创建冒充成功。
- 量化回测的 lookback 仅用于指标预热，不能在请求 `start_date` 前形成仓位、损益、费用或交易。请求区间首点以 `initial_capital` 起算，首个区间内收盘信号最早在下一有效交易 bar 执行；曲线、摘要和交易均不得携入预热期状态。
- `trades[].pnl/pnl_pct` 保持毛价差语义，`commission` 保持该闭合交易买卖双边总成本，字段 shape 不变；`summary.wins/win_rate`、Monte Carlo 与 walk-forward 胜率统一按 `pnl-commission` 的净收益判定。净收益为零不算赢，bootstrap 与收益/Sharpe 继续以已扣费 equity 为准。

## K-26 VERIFYING 恢复与影子账户样本外可比性【已实现·真核 PASS·证据 `00ad3d3dce9d5b0b3e5309a7b8e7c2d5db56a025`】

- watchlist 公共 stage 枚举不新增失败态，普通生命周期转移继续 forward-only。唯一补偿例外：ACTIVE+VERIFYING 行在无同属主同代码 active `report.stock_analysis` 任务时，可由系统恢复扫描以 CAS 回到 CANDIDATE；终态失败/取消可即时恢复，无任务或“任务成功但无报告”须越过内部宽限。若用户报告权威表 `report_documents` 已存在同属主同 `subject_ts_code` 的非撤回 `stock_analysis`，则事实优先，扫描把该行推进 VERIFIED，不得回退到单查 legacy `reports`。其他 stage、ARCHIVED/非 ACTIVE 与跨属主数据不得改变；公开 watchlist/task/report shape 不变。
- 影子账户分析必须采用互斥的纯时间训练窗和评估窗：策略规则、参数、股票池与证据只读训练窗；实际对照和影子回测只覆盖评估窗，执行不得早于 `evaluation_start`。样本不足必须失败并不落成功结果，禁止退化为全期同训同测。inferred provenance 可 additive 暴露切分政策和 train/eval 起止、行数、roundtrip 数；规则 source 只能指训练行。
- `actual_vs_shadow` 的既有指标项和 `{actual,shadow,delta}` 键保留，并可 additive 增 `comparable/reason/actual_basis/shadow_basis`。只有定义、费用和采样基础一致的指标才允许计算 delta；当前实际收益率与影子 equity return、实际逐交易非年化 Sharpe 与影子日收益年化 Sharpe不可比，二者 delta 必为 null。win_rate 仅在双方均按扣费后闭合交易且评估 universe 被训练 universe 覆盖时可比；空值或不可比不得补 0。
- POST 任务信封、GET 属主隔离、shadow account 顶层字段与数据库 schema 不变；嵌套 additive 元数据和既有 delta nullable 属兼容演进。前端如消费 delta，必须把 null 渲染为不可比/短横线而非 0。

## K-27 完整停机补偿与 A 股调度日历【已实现·真核 PASS·证据 `533ccd82f85abb558662a33c0cf00eabccc01237`】

- `data.catchup_once` 的 `factor_snapshot_catchup` / `event_validation_catchup` action ID 保持兼容，但其执行单位分别升级为完整 canonical `market.research_snapshot_pipeline` 与 `event.postmarket_pipeline`。核心数据推进后须按最终数据库边界动态重算；首个叶子新鲜不得冒充下游快照、收益、验证或 event-study 完整。链内失败立即停止该链，独立 action 可继续，父任务最终状态必须反映任一子链失败；公开任务信封、payload 隔离和错误净化不变。
- 自动 scheduler 的 `skip_holidays=true` 统一表示 SSE `trade_calendar.is_open=1`，并同时约束 cron 与 interval 槽。`alert_evaluation` 只在上海交易日的 `[09:30,11:30]`、`[13:00,15:00]` 以 5 分钟确定性槽自动运行；非法时段不创建 job/task，不以执行后 SKIPPED 充数。日历缺失/故障 fail-closed，manual trigger 不受自动时段限制。
- `postmarket_fundamental_incremental` 每个上海自然日 22:00 均运行，VIP ann-date payload 与幂等键使用同一 claimed slot 的上海日期（跨午夜补槽不漂到执行日），从而覆盖周末披露；manual 无 slot 时使用显式日期或上海当前日。工作日四表、重试及逐股 fallback 语义不变。scheduler 注册数不因该修复增加，公共 API/响应 shape 与数据库 schema 不变。

## K-28 风险数据诚实与告警规则不变量【已实现·真核 PASS·证据 `2447508af00232ed510282c0eb56f905228d8ed1`】

- 非空组合的全部持仓因子计算失败时，风险结果必须显式降级：`freshness=degraded`、`data_as_of=null`、confidence 为 LOW/0，并保留按持仓权重计入缺失的占位证据；不得把“没有任何成功因子”解释为 fresh 或中等置信度。部分失败按真实失败权重降低置信；空账户/100% 现金是合法真空，但零压力损失不得生成虚假 MEDIUM risk driver。现有风险字段不删不改，可 additive 暴露 `degraded/degrade_reasons/input_version`。
- 组合风险快照命中必须绑定实际输入版本，至少覆盖账户/现金、持仓、成交、持仓因子文档与报价证据；同一输入稳定，任一承重输入变化必须使旧 Redis/DB snapshot 失效。个股报告输入质量同时核 table-wide 与目标 `ts_code` 覆盖，最终状态取最坏值；目标股无必需数据时不得继承全市场 MAX 而显示 fresh/OK。允许 bump 内部 query version 和 additive `target_gate`，不改变 HTTP 信封、状态码或既有字段语义。
- ACTIVE 告警规则必须满足类型不变量：四类价格阈值规则的 threshold 为正；成本跌破规则必须绑定当前用户明确账户，cost threshold 可为合法 0；估值分位与重大负面事件可继续使用既有默认。PAUSED 可保存不完整草稿，但激活时必须重新校验。成本评估只读指定 `user+account+ts_code` 持仓，禁止跨账户“最新一条”猜测。
- 事件告警 lookback 统一按上海墙钟裁 `[now-lookback, now]`，同一绝对时刻不得随进程 TZ 改变或纳入未来事件。`valid_until` 早于上海业务日的 ACTIVE 规则须在评估轮次内批量转 EXPIRED，且不再产生 eval/trigger/action/notify；当日仍可评估。cooldown=0、分页、price basis、属主隔离、通知/action 既有外形与 scheduler job 数保持。

## K-29 公告洞察与非 TaskRun 错误的公开投影【已实现·真核 PASS·证据 `ea32adecb08fcd8fbd18690c55c7899f3647266c`】

- `GET /analytics/stocks/{ts_code}/announcement-insights` 的成功信封、列表语义、排序、`limit` 与查询次数不变；不新增单行端点。公开 `data[]` 顶层只允许 `id/news_id/announcement_id/ts_code/stock_name/announcement_type/title/key_points/metrics/risk_level/parsed_at`，其他数据库列和未来未知键默认删除。内部查询、表与报告生成链可继续读取完整原始行，公开投影不得反向覆盖或删改内部诊断数据。
- 公开 `metrics` 采用正向 allowlist。业务字段只允许当前抽取数组 `amounts/percentages/shares/dates` 与兼容数值 `dividend_ratio/yield_pct/revenue_yoy/profit_yoy/amount`；解析元数据只允许枚举值 `parse_status=parsed|metadata_only|no_pdf_url|empty_text|download_failed|parser_unavailable|parse_failed` 及非负整数 `page_count/parsed_pages`。类型不符、非有限数、未知状态、未知键及嵌套对象全部省略。`pdf_url/pdf_path/parser/parser_available/parse_error/warnings/evidence_snippets/parse_depth/text_chars/value_score/value_tier/score_reasons/pdf_required/full_pdf_policy` 明确禁止公开；安全修复允许删除这些历史误公开字段，不视为破坏性契约变更。
- 非 TaskRun 异常统一经集中式公开错误基座处理：异常路径生成新的随机 `TASK-ERR-[A-F0-9]{32}`，以同号 `logger.exception` 记录完整内部栈与上下文，公开值只含固定类别文案和该 reference；异常正文、普通异常同名属性或正文中的伪 reference 一律不可信。只有基座自身生成、进程内 provenance 完整且 category 匹配的 carrier 可在同一投影链幂等保留；普通字符串即使逐字匹配 canonical 文案，或经 `str()`/JSON/数据库回读，均须丢弃 reference。投影为异常路径 O(字符串长度)，成功路径不得增加数据库查询、外呼、轮询或结果深拷贝。
- `POST /trade-journal/analyze` 的成功信封不变；413 上传上限、422 缺账户与既有 409 并发冲突继续保留可行动语义。文件不存在固定为安全 404，其他已知输入错误走固定 400 文案；未知/派发异常固定为 `503` 且 `detail="任务派发失败，请稍后重试。 Reference: TASK-ERR-…"`，不得拼接 `str(exc)`。上传路径、原始异常、SQL/DSN/凭据不得进入任一响应。
- 盘前报告 `sector_digests_meta.degrade_reasons[]` 的 `{stage,reason}` 形状不变。`calendar/parse` 等既有确定性业务原因可映射为固定安全文案；`llm/followup_llm/node/unknown` 异常只按 stage 输出固定“暂不可用”类别，可附基座 reference。新生成报告在落库前即不得携带 raw；历史 `reports.sections` 仍须在公开读面再次投影，防止旧存量绕过。`degraded`、双覆盖率、`llm_omitted`、真无新闻/模型弃权语义不变。
- `GET /quote/fund-flow/{ts_code}` 的成功信封、200 降级、`source_quality/cached/fallback_used/points/latest/summary` 与金额单位不变。公开 `error` 及可能透传的 `errors[].error` 只允许固定“资金流数据源暂时不可用”加合法 reference；coverage 缺口使用固定“资金流覆盖不完整”，不得返回 provider 原文。真实空数据、缓存命中、合法零值和 partial/fallback 判定不得因净化改变。
- 上述所有公开 JSON（含一行列表、历史盘前报告与 200 降级）必须对 Python traceback、Unix/macOS/Windows/UNC 路径、SQL、DSN、token/secret/password、provider 原文、嵌套未知键与伪 reference 默认拒绝；内部日志须能以公开 reference 精确定位同次完整异常。K-27 TaskRun 投影、成功业务结果及全仓其他 `str(exc)` 不在本批范围。前端 FE-AUDIT-017B 继续作为 DOM/toast 纵深防御；本批真核 PASS 前不得把 Network 全链标为关闭。

## K-30 交易日志流式上传与交易复盘稳定分页【运行时上线·后端最终真核 PASS·2026-07-21】

- `POST /trade-journal/analyze` 保留现有 JSON `file_content_base64|file_path`、成功信封、幂等、409/413/422 与错误投影语义，同时 additive 接受 `multipart/form-data`。multipart 固定使用单个 `file` 文件 part；`account_id/persist_reviews/source_type/analysis_type/filter_expr/idempotency_key/dispatch/timeout_seconds` 作为普通 form field，类型与默认值沿用 JSON 契约。multipart 不接受 `file_content_base64/file_path`，缺文件、重复文件、未知文件扩展名或非法 field 固定 400；`persist_reviews=true` 缺账户仍为 422。
- multipart 文件必须经请求流/`UploadFile` 分块写入当前用户 `data/import_uploads/trade_journal/{user_id}/` 沙箱中的同目录临时文件，边写边统计字节与 SHA-256，超过 `UPLOAD_MAX_BYTES` 时在完整下载前 413；完成后 `flush+fsync`，再以同目录 atomic no-clobber 发布到内容寻址终名（当前实现为 hard-link，既有同 hash 绝不覆盖）。禁止 `await request.body()`、无界 `UploadFile.read()`、整文件 bytes/Base64 副本或用户文件名决定路径。断连、取消、校验失败及任务尚未取得文件所有权时只精确清本次临时/新文件；既有同 hash 文件和已由 TaskRun 引用的文件不得误删。一次请求只创建/复用一个 TaskRun，只 dispatch 一次。
- `/analytics/report-readiness/scan` 的请求与响应 JSON 逐字段不变；相同 `user_id/account_id/规范化 ts_codes/limit` 使用 30 秒成功结果短缓存和同 key single-flight。只有 owner 执行真实扫描，contender 等待并复用同一结果；缓存值不得附加内部 cache/lock 元数据，不缓存异常或部分构造值。key 必须包含租户与完整参数，锁释放须 owner-token fencing；Redis 不可用时诚实回落既有扫描，不能返回别的用户或旧参数结果。正常 Redis 下 10 个同 key 并发每 30 秒最多一次真实扫描，不同 key 可并行。
- `GET /investment-accounts/reviews` 默认无 `paginated` 时继续返回原 `data: AccountReview[]`，过滤、排序、字段及序列化逐字段兼容，禁止静默默认截断。additive `paginated=true&limit=50&cursor=`（`limit=1..100`）返回 `data={items,total,limit,has_more,next_cursor}`；首屏省略 cursor，末页 `next_cursor=null/has_more=false`。`items` 行形保持不变。
- 分页采用基于 `review_date DESC,id DESC` 的快照 keyset，不采用 OFFSET。首屏固定属主/account 过滤下的 `snapshot_max_id`，后续 cursor 同时携带 snapshot、末行排序键及 account 作用域；新插入的更大 id 不得进入既有翻页会话。非法、过期形状或 account 不匹配 cursor 固定 400，任何 cursor 都不能绕过 `user_id` 与 `_owned_account`。`total` 表示该快照内同一过滤条件的总数；并发新增时三页不得重行或漏掉快照内行。
- 分页 SQL 必须先在 `account_trade_reviews` 上按属主/account/snapshot/keyset 过滤并 `ORDER BY review_date DESC,id DESC LIMIT limit+1`，再只为页内行 JOIN account/trade，禁止 `.all()` 后 Python 切片或逐行查询。应提供覆盖无 account 与指定 account 两种排序的复合索引；迁移、`schema.py` 与 `ANALYZE account_trade_reviews` 同步。页大小 50 时查询、响应与 Python 内存均为 O(50)。

## K-31 ADMIN AUTO 主题候选发现【运行时上线·后端真核 PASS】

- 新增 `GET /admin/themes/auto-candidates?status=ACTIVE&limit=50&offset=0`，仅 `ADMIN` 可访问；普通用户固定 `403`。成功信封为 `data={rows,total,limit,offset}`，`limit=1..100`、`offset>=0`，默认只列 `kind='AUTO' AND user_id IS NULL AND status='ACTIVE'`，显式 `status=ARCHIVED|REMOVED` 按同一边界过滤，稳定 `id DESC`。
- `rows` 复用现有主题业务字段，并明确包含已在运行时存在的 `member_count` 与 `avg_pct_chg`；合法零成员为 `member_count=0`，无行情均值为 `avg_pct_chg=null`。统计只允许一次页内批量读，禁止逐主题 N+1。
- 既有 `GET /themes` 的 SYSTEM/私有可见性、参数与 JSON 逐字段不变，不得因 admin 身份偷偷混入 AUTO。既有 `POST /admin/themes/{id}/adopt|reject` 继续分别执行 `AUTO→SYSTEM` 与 `AUTO/ACTIVE→AUTO/ARCHIVED`；动作后候选 total 必须按真实终态刷新，不新增第二套收养写口。

## K-32 Handoff 尾项：告警距离量纲、已实现盈亏总额与分页声明【后端运行时真核 PASS】

- `AlertRule.last_distance_pct` 是存量兼容字段，继续逐值返回且不得改数据库列、历史值或评估公式；新客户端不得再凭该名字假设所有规则都是百分比。additive 新增 `last_distance`（与存量值逐值相同、零值保留、不缩放/舍入）和 `last_distance_unit`，枚举固定为：价格四类 `relative_ratio`（`(price-threshold)/threshold`）、`DROP_BELOW_COST_PCT` 为 `ratio_delta`（`cost_drop_ratio-threshold_ratio`）、`VALUATION_LOW_PCTL` 为 `percentile_delta`、`MAJOR_NEGATIVE_EVENT` 为 `score_delta`；未知类型为 `null`。create/list/detail/update/delete 的公开 AlertRule 投影必须同形，投影不得原地修改数据库行。
- `GET /decision-journal` 的 `data.summary` additive 增 `total_realized_pnl`，精确定义为 `SUM(realized_pnl) FILTER (WHERE status='FILLED')`，与同一属主及 `ts_code/start_date/end_date` 过滤完全一致。SQL `SUM` 自然跳过 null；无 FILLED 或全部 FILLED 尚未核算时为 `null`，合法总和 `0` 必须保留为数值零。不得用 `avg_realized_pnl×filled_plans` 反推，不新增查询或改变既有均值、采纳率、by_symbol/recent。
- OpenAPI 声明与既有运行时对齐：`TradePlanListResponse={rows,total,limit,offset}`；`AlertRuleListResponse={rows,total,limit,offset,price_basis}`，不再声明不存在的 `items`。本项只改声明，不得让 route/service 经过新的强制序列化，也不得改变空/非空分页 JSON。`AlertRule` 模型同时显式声明上述新旧距离字段及单位枚举；运行时仅允许 K-32 明示的 additive 距离字段变化。

## K-33 因子证据版本、解禁窗口、通知终态与研报任务属主【已实现·真核 PASS·证据 `856e63c53aa5389a700ec3b205653c3a4f93bba0`】

- `/quant/factors` 与 factor research conclusions 的公共 IC 证据只承认风险模型中性化、超额收益口径，并必须携带该口径的 canonical `query_version`。factor-zoo/raw bench 可继续返回其原始验证结果，但不得覆盖或被目录误认成中性化 cache；执行顺序不得改变目录结论。来源不可判定的存量 `v1` 不得重标，按 unavailable 诚实降级，公共字段 shape 不变。
- capital snapshot 的 unlock `summary` 以参数 `days` 定义上海自然日闭区间 `[today,today+days]`；`upcoming_count/upcoming_market_cap/next_free_date` 必须来自同一集合，`next_free_date` 为最近合法日期。原始 `items`、错误降级和响应 shape 不变。
- alert trigger 的 `notify_status` 语义固定为：无需发送 `SKIPPED`、所有选定渠道成功 `SENT`、成功与失败并存 `PARTIAL`、全部失败或通知层异常 `FAILED`。`POST /notifications/send-report` 的 `{report_id,any_ok,results}` 不增删字段；只有全渠道成功可推进报告为 SENT，部分/全失败不覆盖原报告状态。逐渠道通知审计状态保持原真值。
- `research.pdf_analysis` 的异步成功包含 PDF 解析与对象归档/注册均成功；归档失败必须进入任务 retry/final failed，不能返回 succeeded。`POST /research/insights/{info_code}/async` 现在要求登录，TaskRun 归当前用户；同用户同 canonical 幂等单派发，不同用户隔离，公开 enqueue task 与公共任务三出口一致为 `payload=null` 且隐藏 lease/fencing 字段。属主轮询 200、非属主 404、admin 可查；派发/执行异常只公开集中净化文案与可信 reference。

## K-34 信号、可交易性与新闻事件正确性【已实现·真核 PASS·证据 `930216d4b501081fe07ae2e0f18a66486f687fc5`】

- 技术指标边界固定为：平盘 RSI=50、纯上涨=100、纯下跌=0；零宽 Bollinger 不构成突破，等于轨道不算突破，上/下轨信号互斥。market style 的市值与估值分桶分别使用各自有效样本。上述只纠正内部结论，不改变既有公开 field set。
- 推荐统计保留 `avg_return` 的原始收益语义，additive 新增 `direction_adjusted_return`：BUY 取实际收益原值，SELL/REDUCE 取反，WATCH/HOLD/无方向排除，合法零参与，空集合为 `null`；counts 与 win-rate 不变。可执行建议 fail-closed：BUY/ADD 必须明确 `can_enter=true`，SELL/REDUCE 必须明确 `can_exit=true`；异常、空值、缺失或 false 都不得写入可执行推荐。
- Tencent 无成交停牌签名继续使用既有 `SUSPENDED` 状态：当现价等于昨收且价格为正，同时成交量/额为零或缺失、开高低为零或缺失时，不得冒充 live quote；有正成交量的平价交易仍为 OK。stock-analysis/report 只允许 `status=OK` 的实时报价进入 live 结论，其他状态回退日线并把公开实时 pct/time 置空；原始 quote/status 证据仍保留在内部输入。
- 有 query 的新闻搜索是**有界相关性检索**而非全历史穷举：FTS、title substring、summary substring、title similarity 四个候选臂必须先应用与公共请求相同的 source/sentiment/impact/ts_code/news_type/hidden/非撤回过滤，再各自按本臂相关键与 `有效事件时间 DESC、id DESC` 稳定截取最多 `5000` 个 ID；四臂并集最多 `20000` 个 ID。随后只对该集合一次性聚合 link confidence，并沿既有公式统一精排为 `ranking_score DESC、有效事件时间 DESC、id DESC`；cursor 绑定 normalized query、score 与末行键，故同一数据库快照内在该有界候选池中稳定无重漏。不得对候选逐行 LATERAL 查询 links，也不得把臂上限写成响应字段或宣称搜索穷尽全部历史。无 query 的旧时间排序、cursor 与 JSON 保持兼容。事件叙事等级包含 `L1>L2>L3`，成员输入顺序不得改变代表等级。
- 新闻 direct impact 仅接受合格、非 RETRACTED 的已解析链接；`ambiguous_unresolved` 与 `llm_rejected` 不得生成影响，显式 ID 入口也不得绕过。修订/撤回仅删除目标新闻的 source link，共享 event 仍有其他合格 ACTIVE source 时保留；无来源 orphan 才级联清 event return/impact/entity/link/record 并从 narrative members 移除。文章状态、旧图失效与新图发布必须原子，失败时旧文章与旧图保持完整可见。
- 事件因子的既有 directional return mean/positive-rate/decay 字段按方向调整收益解释：positive 使用原 return，negative 使用相反数，neutral/mixed/unknown 不进入方向收益分母，合法零保留；样本数、validation-status 计数与 verdict win-rate 原语义不变。真实公开/生产消费的 factor-stats 单股与 global 有界选样顺序固定为有效事件时间降序、impact `id` 降序，`id` 是同一时刻的唯一稳定兜底。内部 `effective_time` 仅用于保持该顺序与索引，不得新增到公共响应。曾为旧 readiness live-compute 路径增加、现已零生产调用的 Top-20 batch 不是公共契约，必须删除而非新增 primitive 表、索引或并发分片维持。除 `direction_adjusted_return` 外，本批公共 envelope/field set 不增删。

## K-36 财报期间、学术分数与 GARP/CMRA【已上线·K-36 真核 PASS】

> 本节是 K-36 `FUND-PERIOD` 的已验证实现终态。它只纠正累计财报的期间身份与缺失语义；现有 endpoint、信封、权限、PE 锚、因子权重和 advisory 边界不变。

- **PIT 与 anchor**：历史/回测/因子验证继续只使用 `ann_date <= as_of_date` 的最新 vintage。每个指标必须携带自己的 anchor period；跨 income/balance/cashflow/financial-indicator 只允许 `end_date` 精确相等，禁止用“各表最新一行”或邻近期拼接。请求 anchor 缺字段时返回 component-level missing，不得静默退到旧完整报告期并冒充当前。
- **TTM 公式**：年报 anchor 的 TTM 为该年累计值；Q1/H1/Q3 为 `FY(y-1)+YTD(anchor)-YTD(same period y-1)`。current 与 prior-year-same-period 的 TTM 分别重建，使用最近 9 个唯一报告期，保留每个字段的 anchor/previous-FY/previous-same-period provenance。缺任一来源只使该字段 insufficient；禁止线性年化、补零、借别期或由累计 EPS 猜同比。
- **同比**：YoY 仅比较 current TTM 与恰好 `year-1`、同月同日的 prior TTM。相邻季度、跨两年和无合法上一年日期均为 insufficient；不再提供 `latest_vs_previous_period` 回退。收入、归母净利、经营现金流、营业利润等累计流量都服从同一规则。
- **Academic scores**：`academic_fundamental_scores` 现有顶层与三个 score key 保留；每个 score additive 提供 `status`、`period_basis="ttm"` 与 field-level `source_periods/missing`。Piotroski `status` 仅为 `ok|partial|insufficient_data`，raw `score/max_score/available_components/components` 保留；缺组件是 unknown 而非失败，只有 9/9 完整时才进入 academic composite。Altman `status` 仅为 `ok|insufficient_data`，point-in-time balance 使用 anchor、X3 使用同 anchor TTM operating-profit/total-profit proxy，且不受 Beneish 其他字段完整度牵连。Beneish 继续使用 `ok|insufficient_data`，current/prior 所需 8 项不完整即不出 M 值，且仍只是低置信连续诊断。顶层 `confidence` 改为三个模型“可用组件数/所需组件数”的平均覆盖率；`factor_score` 只平均完整模型，不把 missing 当 0 分；缺失 risk signal 的 active/severity 保持 null。
- **GARP**：`GET /analytics/stocks/{ts_code}/valuation-verdict` 和 portfolio valuation 的 `growth_pct` 改为归母净利润 TTM YoY。prior TTM 必须 `>0`；prior 为 null/0/负数时 `growth_pct=null,peg=null`，不得给出 GARP/合理/偏贵的 PEG 判定。prior>0 且 current<=0 时可返回真实负增长，但 PEG 仍为空。现有字段不删除，additive `growth_provenance` 为封闭对象 `{status,period_basis,current_period,base_period,reason_code}`：`period_basis` 固定 `ttm_yoy`；`status` 仅为 `ok|insufficient|not_comparable`；两个 period 为严格 `YYYY-MM-DD|null`；`reason_code` 仅为 `ok|missing_current_ttm|missing_previous_ttm|non_positive_previous_ttm|invalid_period`。批量详情与单股同形，合法 0 不被 null 吞掉。
- **Factor/risk input**：公开 factor snapshot 字段集合不删除。Growth 的 statement fallback 只用 TTM revenue/TTM attributable profit，EPS 只有 provider 明确可比同比才可用；Earnings Yield 的 cash leg 使用 TTM CFO，`1/pe_ttm` 与 forecast leg不变。缺 period/field 时该 descriptor missing，不得把累计 Q1/H1/Q3 与 FY 数值直接比较，也不得改权重来掩盖 coverage。
- **CMRA**：仍取最近最多 12 个 21-session excess-return 月桶；对最近 1..12 月形成累计路径 `Z_k`，CMRA=`max(Z_k)-min(Z_k)`。不足样本与 null 规则不变；repository 预计算与 quant fallback 对相同输入必须逐值一致。
- **兼容与诚实性**：所有改动只增 period/provenance/status 可观测字段并纠正数值；不删除旧字段、不改变默认 endpoint/envelope/属主语义。输入行不得因投影被修改。missing/partial/insufficient 不补默认值、不伪装完整；响应模型/OpenAPI 必须与实际 additive 字段一致。

## K-37 账户 CSV 导入与手工成交软撤销【已实现·真核 PASS·证据 `66228405d2416d13b838b14015c74180a253821b`】

> 本节只锁 K-37 的公开账户契约。它不授权前端在后端真核前开放入口，也不改变“系统永不下真实订单”的执行边界。

- **CSV 导入端点**：恢复 `POST /investment-accounts/{account_id}/imports`、`GET /investment-accounts/imports`、`GET /investment-accounts/imports/{batch_id}/rows`、`POST /investment-accounts/imports/{batch_id}/confirm` 与 `POST /investment-accounts/imports/{batch_id}/revert`。信封保持 `success/message/data`；batch/row/preview/confirm/revert 使用显式封闭模型。列表与 rows 只见当前用户数据，错账户/跨用户与不存在统一 404。
- **上传输入**：create preview 推荐 `multipart/form-data` 单 `file`，只支持 `.csv/.xlsx/.xls`、decoded 文件最大 20 MiB、最多 100,000 行；JSON 兼容输入只允许当前用户 `data/import_uploads/account_import/{user_id}/` 内容寻址沙箱内已发布 `file_path`。未知/重复 part、绝对路径、`..`、跨用户目录、超限、断连和取消 fail closed。服务端文件名/路径、临时名、栈、SQL/DSN 与凭据不进入公开结果。
- **导入语义**：broker template 仅为既有 `STANDARD|CITIC|GUOTAI_HAITONG|HUATAI`。未知或空 side、空/坏/未来 trade date、坏非空数字均把该行标为 INVALID，禁止默认 BUY、补今天或补 0；合法 fee/tax/amount=0 保留。preview hash 绑定文件内容、template 与 column mapping；相同账户同 canonical hash 可幂等复用，跨账户/跨用户不得复用。
- **确认/撤回原子性**：preview 的 batch+rows 同事务；confirm 的行分类、成交写入、batch/row 终态与账户 positions/cash/realized-PnL 重放同事务；revert 的 imported trades/rows/batch `ACTIVE|CONFIRMED→REVERTED` 与账户重放同事务。故障不得留下成交/持仓半态。重复 confirm/revert 返回既有终态且不产生新成交、重复重放或时间戳漂移。`PARTIAL_CONFIRMED` 只表示同一事务中已明确分类的行，不表示逐行 commit。
- **手工成交撤销**：新增 `POST /investment-accounts/{account_id}/trades/{trade_id}/revert`，请求体为 `{reason:string}`（trim 后 1..500）。首次成功 200 返回 `data={trade,reverted:true,recalculation}`；已撤销重放 200 返回同一 trade、`reverted:false,recalculation:null`，数据库行与时间戳不再变化。原交易只允许 `ACTIVE→REVERTED`，不提供 PUT、原地改值、恢复 ACTIVE 或硬 DELETE；更正通过撤销后调用既有 create 新增正确交易。
- **手工/导入边界**：`import_batch_id IS NOT NULL` 的成交不得逐笔撤销，固定 409 `detail.code="IMPORTED_TRADE_REQUIRES_BATCH_REVERT"`；用户应调用 batch revert。非属主/不存在同形 404。首次撤销的条件更新与账户重放同事务；并发只有一个请求返回 `reverted=true`，其余读取终态并幂等 200。trade plan fill/review 等历史引用保留，不级联删除。
- **成交读取**：`GET /investment-accounts/trades` additive 增 `include_reverted=false`；默认值下旧 ACTIVE 结果与排序保持兼容，显式 true 才返回 ACTIVE+REVERTED。`AccountTrade` additive 增 `status:"ACTIVE"|"REVERTED"` 与 `updated_at`，不得公开 `trade_fingerprint/import_batch_id`。合法零和既有 reason/source 保留。

## K-35 账户归因快照与异步刷新【目标契约·Phase A 真核 PASS / 普通用户切换未上线】

> 未完成任务：`ATTRIBUTION-SNAPSHOT-V1-PUBLIC`；唯一状态登记见 [`TASKS.md`](TASKS.md#attribution-snapshot-v1-public)。内部 Phase A 实现提交为 `8f431b85fbfbd2cc933d53a9e7eb6a172c5fc2c7`，合批真核 actual master 为 `bcde4bbdd8a8cc94ff2f041833e5308aaad960fb`；这些证据不授权普通用户切换。

> 本节锁定的是归因重设计的**未来公开契约**；普通用户 snapshot GET/refresh 仍未上线。同步 R5 pack 已安全回退；旧同步 GET 也只是过渡实现，不获得性能 PASS。迁移 113 的 `attribution_market_returns` 是已验证的精确市场收益事实，继续保留；不得复活迁移 096 已退役的 `attribution_report_snapshots`。2026-07-25 Entry 已 COMPLETE，唯一选择 immutable versions + mutable current state + independent attempt ledger；现只授权 `ATTRIBUTION-SNAPSHOT-V1-A` 内部 storage/input-generation/fenced worker/admin-only shadow，以下公开字段与普通用户行为不得因 Phase A 改变。

- **计算身份与幂等**：snapshot identity 固定为 `user_id + account_id + canonical_start_date + canonical_end_date + benchmark_index_code + methodology_version`；refresh idempotency key 在该 identity 上再绑定 `input_version`。`input_version` 至少覆盖账户成交与现金、交易日历、前复权报价、指数成分、`attribution_market_returns`、factor exposure/return、specific return、covariance/specific-risk 的版本化证据。不同用户、账户、窗口、benchmark、methodology 或 input version 不得复用结果。
- **窗口**：省略日期的默认窗口以请求时上海自然日为 `end_date`，`start_date=end_date-365` 个自然日；显式窗口规范化后形成独立 identity，必须精确计算，不得借用其他窗口、隐藏截断或改成“最近若干交易日”。PIT 口径固定为 `t-1` exposure 配 `t` return，报价与超额收益使用前复权；specific return 使用冻结事实；covariance/specific-risk snapshot 不得晚于 exposure date，最大自然日 age 为 31，超过即诚实缺失。
- **纯读 GET**：`GET /analytics/portfolio/attribution` 只读取与 identity、input version 和当前属主匹配的 last-good snapshot；不得同步计算、写库、派发 TaskRun、等待 refresh，用户与 admin 路径均不得有 live fallback。命中返回既有顶层 `available/window/factors/specific_return/total_excess/residual/note`，数值与 percent 口径不变；miss 返回既有 `available=false` 空态并带下述 snapshot metadata，HTTP 信封与属主 404 语义不变。
- **异步刷新**：未来新增 `POST /analytics/portfolio/attribution/refresh`，鉴权、账户属主、参数规范化与 GET 一致，成功信封使用既有 `{success,message,data:{task,dispatch}}`，TaskRun 公开投影继续 `payload=null` 并隐藏 lease/fencing 字段。同 identity+input version 只允许一个活跃任务和一次派发；事实输入变化生成新版本。账户成交/现金变动以 debounce 触发，活跃账户默认窗口可由每日市场/风险批次触发；显式历史窗口只按需计算并有明确 retention。admin 批量刷新也必须异步。
- **Phase A admin shadow**：Phase A 唯一新增 HTTP 是 ADMIN `POST /admin/analytics/portfolio/attribution/snapshot-refresh`。它显式接收目标 user/account、window、benchmark 与 methodology，只用于单 identity 影子计算；先核 admin 与账户属主，响应复用既有 TaskRun enqueue 信封和公开 projector。它不代表普通用户 refresh 已上线，不得被前端或普通用户调用，也不得改变现役同步 GET。
- **内部持久化边界**：Phase A 使用 `attribution_snapshot_identities/versions/states/attempts` 与 `attribution_input_generations/dirty_guards`。version 不可变；current pointer 只能指向同 identity；attempt 独立记录成功/失败与安全 reference。input version 为 domain-separated SHA-256，覆盖完整 identity 及账户、市场、风险各域有序 generation/data-as-of/writer-epoch/complete；dirty 未清、计算前后版本变化或 stale owner 均禁止发布。
- **内部 retention**：identity 活跃期间永久保护 current 与前一 last-good；其余 version/attempt 保留 90 日。无 active TaskRun/lease 的 inactive default identity 90 日后可删，未引用显式窗口 identity 180 日后可删。清理必须有界、可重放并先排除所有 pointer/active 引用。
- **状态二维正交**：公开 additive `snapshot` 固定为封闭对象：`{availability,freshness,data_as_of,generated_at,last_attempt_at,last_attempt_status,input_version,methodology_version,error_reference,coverage}`。`availability` 仅为 `complete|partial|unavailable`；`freshness` 仅为 `fresh|stale|unknown`；`last_attempt_status` 仅为 `succeeded|failed|null`；时间与版本字段均为 `string|null`；`error_reference` 仅为可信安全 reference 或 null；`coverage={complete_periods,total_periods,missing_periods}` 三项均为非负整数且 `complete+missing=total`。
- **状态语义**：`partial` 只表示一次成功计算确有缺失期间且仍产出可解释结果；异常、超时、取消或 lease-lost 不能伪装 partial。`data_as_of` 表示结果事实边界，`generated_at` 表示 last-good 生成时刻，`last_attempt_at` 表示最近一次尝试，三者不得混用。refresh 失败不得覆盖或删除 last-good：有 last-good 时继续返回同一结果并标 `freshness=stale`、`last_attempt_status=failed` 与安全 reference；无 last-good 时为 `availability=unavailable,freshness=unknown`。内部原始异常仅进同号日志。
- **发布栅栏**：后端可先落存储、worker 与只读 API，但在前端明确消费 `availability/freshness`、能可见标出 stale/partial/unknown 前，不得把 stale last-good 对普通用户开放为貌似新鲜的现役结果。旧 `available` 兼容映射为：complete/partial 且确有结果时为 true，unavailable 为 false；前端不得只看 `available` 隐去 freshness。
- **边界与禁止项**：归因保持 advisory/read-only，不产生订单或账户写。禁止以 direct-row 快路继续维持同步重型 GET，禁止放宽已锁性能门、R6 native arrays/NumPy、GUC、隐藏截断、默认窗口缩短、偶然缓存命中、跨属主/窗口复用、失败覆盖 last-good、失败冒充 partial，亦不得为性能再建 migration 114、普通索引或重复 primitive，除非新的 snapshot initiative 经独立规格和真实证据重新授权。

## K-35 新闻搜索专用读模型【目标契约·DEFER NEWS SEARCH / 尚未上线】

> 未完成任务：`NEWS-SEARCH-READ-MODEL-V1`；唯一状态登记见 [`TASKS.md`](TASKS.md#news-search-read-model-v1)。

> 本节锁定的是 `NEWS-SEARCH-READ-MODEL-V1` 的**未来目标契约**，不是当前运行态能力，也不授权 migration 114、外部搜索引擎或开发。当前 `/news/search` 的短词/宽词、FTS/title substring/summary substring/title similarity 四臂各 5000、总池 20000、公共过滤顺序、ranking 公式、page2/cursor 与无 query 旧径继续以上文 K-34 契约为准；R1/R2 性能失败不得改写成语义 PASS。

- **权威事实与派生边界**：`news_articles/news_stock_links/user_news_states` 继续是唯一权威事实；专用搜索面只能是可删除重建的派生读模型，不得成为新闻、链接或用户状态的写入真相。只允许一个明确 writer/indexer owner；每个 `index_generation` 不可变、可审计、可回滚，并绑定明确的 `index_version`、`ranking_version`、源一致快照水位和生成时刻。
- **构建与追平**：全量构建必须使用一致快照和源水位；增量只允许通过事务 outbox 或等价的版本事件幂等追平，重复、乱序、取消和 owner 换代不得产生双写或半成品 active generation。构建/追平失败保留 last-good，不得覆盖、删除或降级改写已验证 generation。
- **检索语义保真**：读模型必须承载 title/summary substring、FTS、similarity、source/sentiment/impact/ts_code/news_type/非撤回资格、effective time、credibility、link codes 与 max confidence。用户 hidden 与其他公共过滤必须在各臂 5000 上限之前生效，禁止候选截断后再过滤。`ranking_version` 必须固定复现当前公式和浮点排序；同一冻结输入的四臂 ID/顺序、ranking explanation、完整响应 bytes、page1/page2 必须逐字 0 diff，不接受 tolerance、舍入或 canonicalization 冒充等价。
- **未来 additive 公开元数据**：读模型激活前，`/news/search` 响应须 additive 增封闭对象 `search_index={freshness,index_version,index_generation,ranking_version,data_as_of,generated_at,coverage,error_reference}`。`freshness` 仅为 `fresh|stale|partial|unavailable`；五个版本/时间字段均为 `string|null`，其中 `data_as_of` 是已纳入事实的源水位、`generated_at` 是 generation 生成时刻；`error_reference` 仅为可信安全 reference 或 null。`coverage` 固定为封闭对象 `{articles,links,user_states,pending_events}`：前三项仅为 `complete|partial|unknown`，`pending_events` 为非负整数或 null。合法零必须保留；未知不得伪装 complete/fresh。
- **cursor generation fencing**：新读面 cursor 必须同时绑定 normalized query、`ranking_version`、`index_generation`、score、event time 与 id。generation 切换后，旧 generation cursor 不得静默落到新 generation 串页；若上一 generation 仍处兼容保留期，可只读路由到该 generation，否则固定拒绝为既有安全 400 cursor 错误。
- **发布与回滚**：只读端只能使用已验证的 active generation。切换顺序固定为影子双读→全量逐字对拍→增量积压为零→原子切 active generation；至少保留上一 generation 直至完成回滚演练。新 generation 构建失败或增量落后时继续返回 last-good，并通过 `freshness/coverage/data_as_of/generated_at/error_reference` 诚实可见；不得切换半成品。旧四臂 PostgreSQL 读面只可用于影子验证和有期限兼容，正式切换后不得作为请求内慢查询 fallback。
- **激活门与禁止项**：重新激活必须另立 `NEWS-SEARCH-READ-MODEL-V1` 规格；开发准入完整 service P95 `≤400ms`，发布门 `<500ms`，并同时通过 SQL/传输上限、逐字等价、cursor fencing、writer 单 owner、outbox 幂等、last-good、切换/回滚和故障恢复真门。禁止继续调 GiST signature、GUC、普通 trigram/FTS 索引或现有四臂 SQL；禁止最短 query、365/730 日窗口、隐藏更小候选上限、查询缓存冒充 owned/versioned 读模型、新 generation 未追平即切换、失败覆盖 last-good或把公共过滤移到臂上限之后。`DEFER NEWS SEARCH` 不阻塞 K-37 及其后续无关批次。

## K-38 账户列表可信估值【已实现·真核 PASS·证据 `bcde4bbdd8a8cc94ff2f041833e5308aaad960fb`】

`GET /investment-accounts` 保持既有 `ApiEnvelope[list[InvestmentAccount]]`、账户排序和全部旧字段；顶层 `market_value` 继续表示 ACTIVE `account_positions.market_value` 的持久化汇总，禁止静默改成请求时估值。每个账户 additive 新增封闭对象：

```text
valuation = {
  market_value: number | null,
  total_assets: number | null,
  as_of: string | null,                    // RFC 3339、带时区
  freshness: "fresh" | "stale" | "unknown",
  coverage: number,                        // 0..1
  status: "complete" | "partial" | "unavailable",
  basis: "latest_bounded_quote"
}
```

- **计算边界**：只估值当前用户账户的 ACTIVE、`quantity > 0` 持仓；属主/账户集合必须先于行情读取确定。行情使用一次有界批量读取，每个标的只接受截至请求时可得的 canonical 最新价格，不允许逐账户/逐标的 N+1、外部实时 provider fan-out、默认价或顶层持久值 fallback。`market_value=Σ(quantity×accepted_price)`；仅 `status=complete` 时 `total_assets=cash_balance+valuation.market_value`。
- **coverage 与状态**：`coverage=有可信价格的 ACTIVE 持仓行数/ACTIVE 持仓行数`。可信价格必须是有限正数；零价、负价和非有限值均按缺报价处理。非空持仓全覆盖为 `complete`；部分覆盖为 `partial`；零覆盖为 `unavailable`。`partial/unavailable` 的 `market_value` 与 `total_assets` 必须同时为 `null`，禁止返回部分和冒充组合总值。合法现金零和既有数值零不得被 truthiness 吞掉。
- **freshness 与 as_of**：全覆盖且所有价格到达最新已收盘上海交易日、没有停牌证据时为 `fresh`；全覆盖但任一价格早于该交易日或标的停牌时为 `stale`，允许返回完整数值；部分覆盖沿已接受价格判断，任一 stale 即 `stale`，否则为 `fresh`；无法形成可靠时效判断或 `unavailable` 时为 `unknown`。`as_of` 是所有实际采用价格中最旧的事实时点，统一为带时区 RFC 3339；日线价格投影为对应上海收盘时点。不得用请求时间、账户更新时间或最早缺失标的时间冒充。
- **空持仓与现金**：账户无 ACTIVE 正数量持仓时固定 `market_value=0`、`total_assets=cash_balance`、`coverage=1.0`、`status=complete`、`freshness=unknown`、`as_of=null`。这是真实空组合零，不与“有持仓但零覆盖”混义。
- **兼容与前端义务**：`InvestmentAccount.valuation` 与其内部字段均须由 OpenAPI 显式封闭（`additionalProperties=false`）；旧顶层 `market_value/cash_balance`、信封、顺序和路由不删不改。前端迁移后以 `valuation` 展示可信市值/总资产，并显式显示 stale/partial/unavailable、coverage 与 as-of；对 `null` 不得补 0。兼容窗内旧顶层字段只作 legacy persisted value，不得与 `valuation.market_value` 混算。

## 变更登记

| 日期 | 变更 | 依据 |
|---|---|---|
| 2026-07-25 | `ATTRIBUTION-SNAPSHOT-V1` Entry COMPLETE，选择 immutable versions + mutable current state + independent attempt ledger；仅放行 Phase A storage/input generations/fenced worker/admin shadow，普通用户 GET/refresh、snapshot metadata 与前端切换继续 HOLD | Entry Evidence · 冻结 oracle SHA · 两 SQL GET/并发 fencing/disposable 原子门 |
| 2026-07-25 | 解除 `DEFER ATTRIBUTION`，以 `ATTRIBUTION-SNAPSHOT-V1` 进入独立 Entry 取证；公开 snapshot/GET/refresh 目标契约不变，尚未授权 DDL 或开发 | 用户开批裁定 · K-35 Safety Revert PASS · migration 113 primitive PASS |
| 2026-07-25 | K-38 账户列表市值选择方案 A：保留顶层持久化 `market_value`，additive 增封闭 `valuation`，锁定有界批量重估、coverage/status/freshness/as_of、空持仓与 partial/null 语义 | K-38 Entry 取证 · 用户裁定 A · `BE-HANDOFF-043` |
| 2026-07-23 | 锁定 K-37：账户 CSV 选择安全复活，恢复 preview/list/rows/confirm/revert 但强制用户沙箱、有界解析和账本原子性；手工成交采用不可变原记录的 ACTIVE→REVERTED 软撤销，修改通过撤销后新增完成 | CSV 命运 · B-P1-12/13/14 · BE-P2-03 · B-P2-09 · `BE-HANDOFF-042` |
| 2026-07-23 | K-36 FUND-PERIOD 与 DP-G 合批真核 PASS，财报期间公开终态由“待实现”转为已上线 | K-36 Codex-DB final gate · `master@d5bf6498` |
| 2026-07-23 | 锁定 K-36 `FUND-PERIOD`：PIT 精确期间、9 期双 TTM、严格上一年同期、Altman/Beneish 独立完整门、Piotroski 组件覆盖、GARP 正基数及 CMRA 累计路径；valuation additive `growth_provenance` | BE-P1-02/03/04/08/09/28 · CA4-P1-06 · CA5-P1-12 |
| 2026-07-23 | K-35 News 选择 `A / PRESERVE + DEFER`：现有四臂/排序/cursor 语义保持，News 不记 PASS并抽为独立 `DEFER NEWS SEARCH`；锁定未来 owned/versioned generation、异步增量索引、last-good、additive freshness/coverage/version 元数据与 cursor generation fencing，尚未授权实现 | K-35 News R1/R2 全量真门 · 裁定顾问 `PRESERVE + DEFER` |
| 2026-07-23 | 将账户归因从 K-35 同步 GET 性能回炉中剥离为独立 `DEFER ATTRIBUTION`：锁定 owned/versioned last-good snapshot、纯读 GET、异步 refresh、默认上海 365 自然日窗口、31 日风险 freshness 与 availability/freshness 二维公开终态；该目标尚未上线，须先安全回退未部署 R5 pack | K-35 R5/R1 真核与只读探针 · 裁定顾问 `REVERT AND REDESIGN` |
| 2026-07-21 | K-34 R4 规格纠偏：readiness 已迁至 factor snapshot 批读，Top-20 event-factor batch 为零生产消费者死路径；撤销其 synthetic 性能契约，保留真实单股/global 稳定选样与公开语义并以删码收口 | `K-34-R2/R3` 真库证据 · 当前 master 可达性反查 |
| 2026-07-21 | K-34 DP-E pre-probe 后补锁：event factor 截断以有效时间 DESC、impact id DESC 稳定；内部 effective-time 不出公共响应；标题批量去重保持 URL/exact/similarity 既有优先级 | `K-34-DP-E-PROBE` · BE-P2-2/3 |
| 2026-07-21 | 锁定 K-34：技术指标/样本桶边界、推荐方向收益与可交易 fail-closed、停牌报价不冒充 live；新闻搜索排序、链接资格、修订撤回原子图及事件因子方向口径 | Q-P1-05/06/09/10 · Q-P2-02 · CA5-P1-09 · BE-HANDOFF-019 · BE-P1-30/31/32 · CA4-P1-09/10/11 |
| 2026-07-21 | 锁定 K-33：目录 IC 只认中性化 canonical 证据；unlock summary 为上海日有界最近日期；通知区分 SENT/PARTIAL/FAILED；research PDF 异步任务补属主、单派发与归档必需终态 | BE-P1-26 · CA5-P1-08/P1-04/P2-01 · DP2-P1-3 |
| 2026-07-21 | K-32 合批真核 PASS：告警 legacy/new 距离逐值与单位、五 CRUD 同形及零回写成立；decision journal FILLED-only 总额/null/zero/过滤/三 SQL 成立；TradePlan/AlertRule 分页 OpenAPI 已对齐运行时且无强过滤漂移 | `BE-HANDOFF-015/023/031` · K-32 Codex-DB 最终门 |
| 2026-07-21 | 锁定 K-32：保留 `last_distance_pct` 并增加逐值 `last_distance+unit`；decision journal 增真实 FILLED `total_realized_pnl`；TradePlan/AlertRule 分页 OpenAPI 对齐现有运行时 | `BE-HANDOFF-015/023/031` |
| 2026-07-21 | K-31 后端运行时与合批真核 PASS：ADMIN AUTO 候选三状态分页、普通 themes 隔离与收养/拒绝刷新成立；Action Queue 属主条件 CAS、终态单调、幂等时间戳和精确 409/404 并发门成立 | `BE-HANDOFF-030/033` · K-31 Codex-DB 最终门 |
| 2026-07-21 | 锁定 K-31：ADMIN 独立发现 AUTO 主题候选，普通 `/themes` 继续隔离 AUTO；Action Queue 依 K-16 以属主条件 CAS 固化终态单调与 409 冲突形状 | `BE-HANDOFF-030/033` |
| 2026-07-21 | K-30 后端运行时与最终真核 PASS：multipart epilogue 前早 413、原子 no-clobber 文件所有权、readiness 续租/fencing，以及 review snapshot keyset/HMAC cursor/迁移 109 全门通过；前端两消费微车解冻 | `BE-HANDOFF-025/029` · K-30 Codex-DB 最终门 |
| 2026-07-20 | 锁定 K-30：同一 trade-journal 端点 additive multipart 分块入用户沙箱；readiness 同 key 30 秒 single-flight；reviews 默认兼容并增加快照 keyset 分页 | `BE-HANDOFF-025/029` · 用户优先级裁定 |
| 2026-07-20 | 锁定 K-29：公告洞察顶层/metrics 正向 allowlist；交易日志、盘前降级与资金流的非 TaskRun 异常统一安全文案/reference，历史报告读面同样默认拒绝 | `BE-HANDOFF-038/039` · FE-FUNC-AUDIT-016 · `486f3c2` |
| 2026-07-20 | 锁定 K-28：组合风险全失败诚实降级与输入版本化、个股报告目标覆盖；ACTIVE 告警参数/账户、上海事件窗与到期终态闭环 | Q-P1-02/03 · Q-P2-01 · CA5-P1-07 · BE-P1-29/33 · BE-P2-06/07 |
| 2026-07-20 | 锁定 K-27：catchup 复用完整 research/event canonical pipeline；自动 interval/cron 统一服从 SSE 交易日与盘中时段，VIP 公告按上海自然日覆盖周末 | BE-P1-13/15/16 · BE-P2-05 |
| 2026-07-20 | 锁定 K-26：VERIFYING 由有界事实扫描补偿；影子策略训练/评估时间隔离，不同收益/Sharpe 口径不再直接相减 | B-P2-04 · BE-P1-24/25 · `BE-HANDOFF-037` |
| 2026-07-20 | 锁定 K-25：报告/事件待办按已提交事实有界幂等补偿；回测预热期不交易，胜率/MC/WF 统一扣费后净收益 | B-P1-11 · BE-P1-05/06 |
| 2026-07-20 | 锁定 K-24：父任务不得吞子失败；仅从未执行的派发失败可同 task 原子复派；固定权重共同起点与结束平仓 T+1/真实价格日语义 | BE-P1-12/14 · CA6-P1-02 · CA4-P1-07 |
| 2026-07-19 | 锁定 K-21：document 作为用户报告身份/状态权威，report 作为生成 ledger 与系统报告存储；linked 用户报告创建/状态同事务 | CA5-P1-01/02 · REPORT-DUAL-TABLE-UNIFY · `BE-HANDOFF-035` |
| 2026-07-19 | 锁定 K-22：事件报告正文限本轮 event IDs，个股过去 7 天按报告行情日有界且排未来 | BE-P1-37/38 · TIME-ATTR-EVENT-WINDOW · `BE-HANDOFF-035` |
| 2026-07-19 | 锁定 K-19：合成市场新闻以源数据日期归因，stale/unavailable 行业缓存不得冒充今日信号 | Q-P1-01 · TIME-ATTR-Q1-SOURCE-DATE · `BE-HANDOFF-034` |
| 2026-07-19 | 锁定 K-20：计划置信度、告警冷却、市场状态与事件因子的合法零值不得被默认值吞掉 | B-P2-02/05 · Q-P2-02 · BE-P2-04 · REDLINE-OR-ZERO-01 |
| 2026-07-19 | 锁定 K-18：资金流缺失不补零、历史缓存按交易日覆盖判完整并以 `source_quality="partial"` 诚实降级；分时日期/点组同源，`fetched_at` 固定为上海墙钟且不得随进程 TZ 漂移 | CA6-P1-03/P1-05/P2-01·FUND-FLOW-HONESTY/INTRADAY-DATE-ANCHOR |
| 2026-07-08 | 固化 v1:K-1~K-5 终态成文 | 本文 |
| 2026-07-18 | 固化 K-12 报告撤回 200 tombstone：正文/路径/段落/引用清空，补撤回时间与原因；前端显式撤回态、禁采纳 | FE-FUNC-AUDIT-008 · `BE-HANDOFF-031` |
| 2026-07-18 | 固化 K-13 `GET /trade-plans` 真分页信封 `{rows,total,limit,offset}`、过滤与 `id DESC`；前端保留信封并 URL 分页 | FE-FUNC-AUDIT-008 · `BE-HANDOFF-031` |
| 2026-07-18 | 锁定 K-14 `GET /reports?include_first_detail=true` 首行详情 opt-in 合包；默认 JSON 零变、仅首行可附详情、最多两次读且无 N+1 | FE-PERF-AUDIT-004 · `BE-HANDOFF-028` |
| 2026-07-19 | 固化 K-15 `/alert-rules` 真分页信封 `{rows,total,limit,offset,price_basis}`；前端 URL 分页且不得拿当前页冒充全量 | FE-FUNC-AUDIT-009 · `BE-HANDOFF-031` |
| 2026-07-19 | 锁定 K-16 成本价规则账户绑定与 action queue 终态单调/CAS，禁止跨账户最近持仓与终态回退 | FE-FUNC-AUDIT-009 · `BE-HANDOFF-032/033` |
| 2026-07-19 | 固化 K-17 个人 LLM Profile provider/profile/create/update/default/test/delete 与密钥不回显语义；前端完整消费、属主隔离与密钥零驻留真核 PASS | FE-FUNC-AUDIT-009 |
| 2026-07-08 | `watchlist.source` 扩 `TARGETED`/`POSITION_SYNC`(终身不改写) | A-3 洞三 / B-4 洞二 |
| 2026-07-08 | K-5 由「定向新闻独立契约」降级为 `GET /news?ts_code=` + 强度档徽标 | A-3 裁定(K-5 降级) |
| 2026-07-08 | K-1 响应**不包裹** `{items,total}` | AO-3 |
| 2026-07-08 | K-4 `evidence_refs.kind` 以实现真相枚举替代草案 | C-1a~d 上线(`investor_qa_service.py:48` 注:非契约草案 irm_qa) |
| 2026-07-08 | K-4 去 M-easi 前置·关联查询 re-point canonical `event_stock_impacts`(AO-1 废止) | 013 schema + 070 DROP 死表 + `impacts.py:245/270` 写口/扇出实证(架构师亲核) |
| 2026-07-08 | K-4 validation_stats 投影补 `horizon` 可选字段(防 T+1→T+3 静默 fallback 语义漂移) + `/events/chains` 的 `mapping_id` 走 impact `metadata`(非解析脆 impact_path·存量 legacy=null) | K-4 端点裁定①② |
| 2026-07-09 | K-5 `sector_digests` 实现钉死(形状不变):sector=`news_articles.sector_hint`(12 赛道·非 topics)·LLM=5.5 报告线(不进 override·批合成)·门槛 N≥3·**窗口=上一交易日 15:00→生成时刻(交易日历口径)**·cites 硬校验(幻觉 news_id 整条丢·代码执行)·存 `reports.sections` JSON(044·无迁移)·空数组降级 + workflow degraded 信号 | BACKEND-MASTER K-5 条目(五钉裁定) |
| 2026-07-09 | K-5 行级强度档形式化(NewsRow.matched_stocks 已在契约·无 shape 变):inner shape 钉死 `{ts_code,name,relation_type,match_method,confidence}`·**恒为数组(无链=空数组非 null·FE zod `.array()` 非 optional)**·前端取当前 ts_code 的 max confidence 套档·覆盖不变式(所有 `/news` 路径有 links 即投 matched_stocks·补 match_method/theme/fallback 缺口) | NEWS-LINK-CONFIDENCE-PROJECT-001(投影早在主路径·dev 登记②前提修正) |
| 2026-07-12 | 仓位建议 `position-suggestions.suggestions[].current_weight`/`target_weight` 口径修正:股票市值空间 → **资产空间**(`= market_value / total_assets`·含现金)·上限比较/gross/target 全走资产轴·满仓账户退化不变、高现金账户数值变小(shape/类型/percent 不变·zod 无需改) | 公式科学性维修复车 G ④RS-5(`e914fa0`·Codex 真库对拍 1.0000→0.1068=1076/10076)·FE-HANDOFF-045 |
| 2026-07-14 | 盘前简报 `sector_digests` 增补 `sector_digests_meta:{degraded,degrade_reasons}`(投影原丢弃的 degraded·空数组两态可分:真无料 vs 故障空·premarket 恒有此 meta) | 观测性维 O-A H3-1(`_sector_digests_from_sections` 只抽 digests 漏 degraded)·FE-HANDOFF-046 |
| 2026-07-15 | 盘前简报 `sector_digests` 覆盖重构:每结构赛道恒有一条 + 必带 `status`(五态 ready/no_actionable_signal/insufficient_news/llm_omitted/invalid_citations)·`points` 可空;`sector_digests_meta` 加 `structural_coverage`(恒 12/12)/`evidence_backed_coverage`(ready 数·不设硬目标)/`llm_omitted` 计数。代码保结构覆盖 + 模型保观点·禁逼补造 | SECTOR-DIGEST-COVERAGE(task B)·FE-HANDOFF-047 |
| 2026-07-15 | 技术信号/指标复权化(additive·带默认·zod 兼容):`TechnicalSignals` 加 `reason?/degraded(默认 false)/degrade_reasons[]/price_adjustment_meta{}`;`TechnicalIndicators` 加 `price_adjust_mode(默认 "qfq")/price_adjusted(默认 false)/adj_factor_samples?/degraded/degrade_reasons[]/price_adjustment_meta{}`。语义:技术信号一律前复权;缺 adj_factor 整票剔除并 `degraded=true` + reason(不再静默回落 raw·不混口径)。前端可据 degraded 标降级徽标 | 复权缺口①(`fix/qfq-signal-factor-zoo`)·响应字段 additive 后端先行 |
| 2026-07-15 | `GET /market/industry-fund-flow` additive:响应加 `source`/`source_quality`(live/degraded_semantics/stale_cache/unavailable)/`error`(source/error 修前 service 已返但 schema 未声明被 response_model 静默滤掉·脱节补齐);`fetched_at` 转可空(stale_cache 径=原抓取时刻);item 加 `leader_pct_chg`(hyzjl 一备带·东财/stockstar 径 null)。★口径红线:`source_quality≠live` 时 `main_net_amt` 非东财主力净额口径(hyzjl=同花顺净额原义/stockstar 缺字段 null 不补造)·`main_net_pct` 备胎径恒 null 不补造——前端显示须带来源/口径徽标 | 行业资金流备胎链(台账「备胎源探针」段裁定)·四级链 clist→ths hyzjl→stockstar→last-good cache |
| 2026-07-16 | `GET /admin/data-sync/strategy` 响应形变(OPS-PERF ①):`audit` 值改为现成 coverage snapshot(形=`/admin/data-sync/coverage-snapshot` 同源:多 coverage_issues/source_latest_date·少 history_baseline/policy_count);新增 `audit_available`(bool)/`audit_source`("coverage_snapshot")/`audit_generated_at`/`refresh_hint`——无 snapshot 时 `audit=null` 诚实提示(绝不同步跑 27.6s 精确审计);精确刷新走既有 `POST /admin/data-sync/coverage-snapshot/async`(FE-050 配按钮·前端显 audit_generated_at 陈旧度) | OPS-PERF(strategy 27.63s→读 snapshot 23.8ms 实证·admin 端点) |
| 2026-07-16 | 盘前简报 premarket 报告 additive:`report_dates: { report_date, market_data_as_of, news_cutoff_at }`(三时间口径:报告服务日/行情截至=最新已收盘交易日/新闻截至时刻)——存量报告无此键(optional·不 setdefault=诚实缺省)。★口径红线:盘前时刻行情/涨跌幅/强势股全是 `market_data_as_of`(上一交易日)收盘值,前端可显「行情截至昨收 YYYY-MM-DD」徽标;热榜 `trade_date` 自此=最新已收盘交易日(非抓取日)。**⑥作用域投递**:`GET /reports/premarket/latest` 改「当天用户报告优先 → 回退最新系统公共报告(user_id IS NULL·调度产)→ 用户旧报告兜底」;响应加 `scope: "user"\|"system"`(additive)——★FE 徽标义务:用户须看得出报告性质(「系统公共市场」vs「个人账户」) | PREMARKET-DATE-SEMANTICS(report 136 把 07-15 昨收写成「今日」实锤 + 二诊:调度产 user_id=NULL 系统报告·原 latest 只查用户报告=永远送不到·数据诚实红线) |
| 2026-07-22 | `GET /reports/premarket/latest` fallback 修正：上海当天个人仍最高优先；否则个人历史与系统报告按规范化 `generated_at` 取更新者，同刻 user 胜，系统不再按 `created_at` 压序。Additive `freshness{status,report_date,stale_days}` 由后端按上海自然日唯一裁定，旧报继续展示但显式 stale/unknown | BE-HANDOFF-041·latest fallback 新旧比较 |
| 2026-07-22 | `GET /analytics/stocks/{ts_code}/factor-history-summary` 锁为只读 snapshot 路径：只消费已物化 `factor_history_asof`/validation evidence，缺失时以现有 unavailable/error 形诚实返回，禁止 GET 内现算重型有效性、upsert 或用默认数据补齐。既有 `force_refresh/compute_effectiveness_on_miss` 参数保留解析兼容，不再授权同步重算；响应字段 shape 不删。 | K-35·DP-D 慢 GET 只读化 |
| 2026-07-22 | 有 query 的 `/news/search` 锁为四臂有界相关性检索：公共过滤在臂上限前执行，FTS/title/summary/similarity 各最多 5000、总池最多 20000；池内继续使用既有 ranking/keyset，空 query 与公开 shape 不变。不得将其宣称为全历史穷举。 | K-35·DP-D-R3 真实宽词 22 万候选/58 秒取证 |
| 2026-07-16 | Lab 因子验证读写分离:新增纯读 `GET /quant/factors/{factor_id}/validation`；`POST /quant/factors/bench` 默认 `validation_only=true`、snapshot 写显式 opt-in，并加服务端 canonical 幂等与 factor/window Redis single-flight(冲突 409) | PERF-BATCH B-P0-2·BE-HANDOFF-016 |
| 2026-07-16 | 异步任务首批跨时间槽 single-flight：同 canonical 活跃任务复用、不重派；同资源异参返 `409 detail` 并带 existing task id；响应成功 shape 不变 | B-P0-1 Phase A·FE-HANDOFF-051 |
| 2026-07-16 | ops dashboard 加 `metrics` 段(additive·B-P1-8 观测车):`{scope_note, processes[], http.routes[](route/method/count/p50_ms/p95_ms/p99_ms/statuses), worker.{queues[],queue_delay{},outcomes{}}, providers.hosts[], cache.{hits,misses,hit_rate}, llm.task_types[]}`;★诚实口径=进程生命周期内统计+重启清零(scope_note 恒带·非持久时序);无快照时空数组+note(不装有数);前端 passthrough·zod optional | B-P1-8 派工②(授权登记) |
| 2026-07-17 | 账户成交写入新增超卖/amount 422 守恒门；`GET /analytics/portfolio/overview.cash_flow_summary` 从占位改为人工流水真实 canonical 聚合，并增 `manual_cash_balance/trade_cash_delta/current_cash` 分列 | ACCOUNT-CONSERVATION B-P0-01/02 + B-P1-01/02·FE-HANDOFF-052 |
| 2026-07-16 | `POST /trade-plans` 采纳源统一 `report_documents.id`(BE-018·方案 B):`source_report_id` 改可选·恒 documents.id;新增可选 `source_legacy_report_id`(承接旧缓存 reports.id·经影子 `legacy_report_id` 映射归一)——**二选一必填·都传=422**(★不做两段猜查:id_collisions=8·同值双行猜必错);存储/响应 `source_report_id` 恒 documents.id;继承字段改自 documents(citations/confidence/audit_id/external_audit_id/account_id 直供·legacy 非空回查 reports 补 family/portfolio·纯新=None 终态);detail 的 `source_report_title/source_report_type` 同源 documents。★FE:legacy 值改走 `source_legacy_report_id` 或直接传 documents.id·然后撤纯新报告采纳禁用 | BE-018 裁定(方案 B·architect-裁定日志) |
| 2026-07-17 | `GET /admin/data-sync/coverage-snapshot` 转 peek-only(OPS-PERF 孪生修·空态原同步 45s):有快照返快照(shape 零变);**空态返 `{snapshot:null, refresh_hint:"POST /admin/data-sync/coverage-snapshot/async"}`**(原 45s 后返实体·绝不再同步算);`force_refresh=true` 语义改「请求刷新非等待刷新」=转发异步任务返 task id(TaskRunEnqueueResponse 形)。★FE:空态按 hint 触发异步+轮询;force_refresh 径接 task 形 | OPS-PERF 孪生修(前端实测 45s·strategy 同修法镜像) |
| 2026-07-17 | 报告就绪度 GET 转纯读(DP-P0-1):`GET /analytics/stocks/{ts}/report-readiness` 与 `/analytics/report-readiness/scan` 零写(factor snapshot 不再 GET 内物化·persist 归 POST repair/异步任务);readiness 行加顶层 `status: "ready"\|"pending"`(additive)——`pending`=行情覆盖摘要未物化(缓存缺≠数据缺·不再假 FAIL "no data"),服务端已自动排队异步刷新,前端接 pending 态轮询重查、**撤 20s 超时重试**;quality `summary` 有 pending 项时带 `pending_keys[]`·item 状态值域增 `PENDING`(不参与评分/不进 blocking) | DP-P0-1(登记 docs/audits/perf-deep-audit-登记-20260717.md·等价模拟 10.6-16.4×) |
| 2026-07-17 | `POST /trade-journal/analyze` 输入约束收紧：`persist_reviews` 缺省为 `true`；为 `true` 时必须传当前用户拥有的 `account_id`，缺失返回 `422 {"detail":"account_id is required when persist_reviews is true"}`，不得等数据库 NOT NULL 报错；仅需分析、不持久化复盘时显式传 `persist_reviews:false`，此时 `account_id` 可省。成功响应 shape 不变；上传超限仍优先返回 413 | CA3 BE-P1-21·WRITE-GUARD·FE-HANDOFF-055 |
| 2026-07-17 | `GET /analytics/report-readiness/scan` 响应 `items[]` 改摘要投影(DP-P0-1 二次回炉②体积门·200 股 812KB→<100KB):每股保 `{ts_code, generated_at, status, score, grade, can_generate, blocking_count, blocking_keys[], warning_count, warning_keys[], recommended_action_keys[], summary, data_quality_summary}`;砍 blocking/warnings 全对象与 data_quality 完整 items(812KB 主体)。★完整 detail 走单股 `GET /analytics/stocks/{ts}/report-readiness`(零变);`summary` 顶层聚合与 `repaired` 不变 | DP-P0-1 二次回炉(体积门·gzip 归 DP-F 另议) |
| 2026-07-17 | 报告就绪度 GET 改读已物化因子文档(DP-A 方案 B):`GET /analytics/stocks/{ts}/report-readiness` 单股读一次、`GET /analytics/report-readiness/scan` 对全 targets 一次批读 `factor_snapshot_documents.document`，**绝不在 GET 回退实时 `compute_factor_snapshot`**；完整文档沿用 `summary.missing`/`composite_score` 判定，文档缺失或缺承重键则该股返 `status="pending"`、`score=null`、`grade="PENDING"`、`can_generate=false` 并异步刷新。批读故障与真实 miss 分开：故障时诚实 pending、不得为全体盲排 refresh。`POST /analytics/report-readiness/repair` 仍走实时 before/after，不改变 `improved_score` 语义。scan `items[]` 再删 `generated_at` 与嵌套 `summary`，终形保 `{ts_code,status,score,grade,can_generate,blocking_count,blocking_keys[],warning_count,warning_keys[],recommended_action_keys[],data_quality_summary}`；顶层 `summary/repaired` 不变。★FE:pending 必显示「因子快照生成中」，禁显示「可生成」或「0 项阻塞」 | DP-A 三次回炉·方案 B·FE-HANDOFF-055B |
| 2026-07-17 | Tushare 单位口径统一：`/quote/fund-flow` 金额恒为元；`/analytics/portfolio/rebalance` additive 增 `degraded/degrade_reasons`，AUM 缺失固定原因 `AUM 不可得`；Zoo unit-fix 重算版本为 `alpha_zoo_v2_unitfix` 且与历史 v2 不可直接比较 | UNIT-CONSISTENCY 口径规格四栏定稿·FE-HANDOFF-056 |
| 2026-07-18 | 公开 `TaskRunRow.payload` 固定为 `null`，仅 HTTP 出口投影，DB/worker 原 payload 不变；覆盖任务列表、详情、取消 | BE-HANDOFF-026-R2 真核 PASS |
