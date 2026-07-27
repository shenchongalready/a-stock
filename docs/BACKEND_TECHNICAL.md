# 后端技术文档

> 范围：`src/` 后端服务的架构现状、关键基础设施、能力域、编码约定。
> 定位：后端的「架构唯一可信来源」。改后端前先读本文；本文与代码不一致时以代码为准并回头更新本文。
> 最近更新：2026-06-16 主体 + 后续零星增补（历史见文末「演进记录」）。
> **§3 能力域 2026H2 七块已补(2026-07-09·见 §3.5)**:mapping 生命周期(C-0f)/事件研究验证(C-2)/成员证据流水线(C-1 五源)/待办分组端点(K-3)/定向新闻三层(A-3+K-5+NEWS-LINK)/概念板块落库(C-0b)/指数分流 `ts_index_daily`(⑳),并顺补 C-3 事件链 / C-4 主题自动+收养 / K-5 sector_digests。契约仍以 `CONTRACT-FINAL.md` 为准、逐任务终态见 `docs/plans/BACKEND-MASTER.md` §四。

---

## 1. 架构总览

分层（自上而下，依赖只向下）：

- `api/`：FastAPI 路由，负责入参校验、编排、组装响应。**全部是同步 `def` 路由**，由 Starlette 线程池托管（不要随意改成 `async def`，除非整条链路都异步）。
- `services/`：业务逻辑（90 个 service）。事务边界、领域规则在这一层。
- `repositories/`：数据仓储（Timescale/基本面/ClickHouse 等存储访问）。
- `infrastructure/`：基础设施（DB、缓存、LLM、HTTP 基座、异常、日志、任务队列、SQL 标识符白名单）。
- `workflows/`：LangGraph 风格编排（个股分析、盘前等）。
- `schedulers/` + `workers/`：定时调度与 Dramatiq 异步任务。

```mermaid
flowchart TD
    subgraph 同步请求路径
      A["api/ 同步 def 路由"] --> B["services/ 业务逻辑·事务边界"]
      B --> C["repositories/ 仓储"]
      B --> D["infrastructure/ 基座"]
      B --> W["workflows/ LangGraph 编排"]
    end
    subgraph 异步路径
      S["schedulers/ 定时"] --> Q["Dramatiq 队列(Redis broker)"] --> K["workers/ 任务"]
      K --> B
    end
    C --> PG[("PostgreSQL/TimescaleDB")]
    D --> R[("Redis")]
    D --> EXT["外部数据源 / LLM"]
```

技术栈：FastAPI + SQLAlchemy Core（**原生 SQL，无 ORM**）+ PostgreSQL/TimescaleDB + Redis 缓存 + Dramatiq(Redis broker) 任务队列 + OpenAI 兼容中转站 LLM。这套分层与选型是自洽的，不需要推倒重来。

**一次请求的生命周期**（写代码时心里要有这条链）：

```mermaid
sequenceDiagram
    participant C as 客户端
    participant MW as 鉴权中间件(async)
    participant R as 路由(同步 def)
    participant S as service
    participant DB as PostgreSQL
    C->>MW: 请求 + Bearer/Session
    MW->>DB: await run_in_threadpool(同步鉴权查询)
    Note over MW: auth_status 30s TTL 缓存;<br/>不在事件循环里同步查库
    MW->>R: 通过 → request.state.current_user
    R->>S: 编排调用
    S->>DB: fetch_*/execute helper(绑定参数)
    S-->>R: 领域结果
    R-->>C: success_response 或 {"detail":...}(全局异常处理器)
```

---

## 2. 关键基础设施模块（`src/infrastructure/`）

### 2.1 数据库与连接池 —— `postgres.py`

- **engine / session factory 都是进程级单例**：`get_engine()`、`get_session_factory()` 惰性创建并缓存；`_sqlalchemy()` 只 import 一次。`dispose_engine()` 会同时清空 engine 与 session factory（测试/重建时用）。
- **事务**：用 `with session_scope() as session:` —— 正常退出 commit、异常 rollback、最终 close。语义不要改。
- **连接池/线程池参数全部可经 `.env` 配置**（`src/config/settings.py`）：
  - `DB_POOL_SIZE=10`、`DB_MAX_OVERFLOW=20`、`DB_POOL_TIMEOUT=10`、`DB_POOL_RECYCLE=1800`
  - `THREAD_POOL_TOKENS=30`（默认 = pool_size+max_overflow，anyio 线程池上限与 DB 连接上限对齐，避免「线程多、连接少」错配；在 `main.py` lifespan 启动时设置）。
- **多引擎按角色 + 租户注入（RLS，TENANT-ISOLATION-002）**：PostgreSQL Row-Level Security 作多租户结构兜底。`postgres.py` 按角色持有多 engine（owner / runtime `a_stock_app` NOBYPASSRLS / job `a_stock_job` BYPASSRLS）；`session_scope` 经 contextvar + `set_config('app.current_user_id', :uid, true)`（事务局部）注入当前租户；policy `USING (NULLIF(current_setting('app.current_user_id',true),'')::bigint = user_id)`。**总开关 `rls_enforcement_enabled()` = `RLS_ENFORCE AND app_password AND job_password`**，任一缺失则全部回落 owner engine（airtight inert，绝不半启用）；生产 `RLS_ENFORCE` 默认 off，待灰度上线开。历史计划原文见 `docs/archive/plans/ARCHIVE-PLANS-BACKEND-2026H2.md`(TENANT-ISOLATION-002 段);现状/尾巴见 `docs/plans/BACKEND-MASTER.md`。

### 2.2 查询执行 helper —— `postgres.py`（薄封装，**不是 ORM**）

写查询优先用这些 helper，不要再手写 `with session_scope()... .mappings().one()/all()` 样板：

- `fetch_one(sql, params) -> dict | None`（内部 `.one_or_none()`，**多行会抛**，确认唯一性后再用，否则用 `fetch_all` 或显式 `LIMIT 1`）
- `fetch_all(sql, params) -> list[dict]`
- `fetch_val(sql, params) -> Any`（`scalar_one_or_none`）
- `execute(sql, params) -> int`（rowcount）
- `fetch_one_returning(sql, params) -> dict | None`
- `normalize_pagination(limit, offset, *, max_limit)` / `fetch_page(rows_sql, count_sql, params, ...)`（统一分页：limit/offset 校验 + count+rows 封装）

值一律走绑定参数（`:param`）。

### 2.3 SQL 动态标识符白名单 —— `sql_identifiers.py`

**SQL 里凡是要插值表名/列名（无法用绑定参数的部分），必须先过白名单校验**：

- `require_identifier(v)`：正则 `^[A-Za-z_][A-Za-z0-9_]*$`，挡掉引号/分号/空格/括号。
- `require_table(table, *, allowed=...)` / `require_column(table, column)` / `require_columns(...)`：校验在白名单 `ALLOWED_TABLE_COLUMNS` 内。
- `require_discovered_table(table, discovered_tables)`：审计/备份类「从 information_schema 发现的表」用，表名必须来自 DB 发现集。
- `quote_identifier(v)`：正则校验后再双引号转义。

动态 `SET`/列拼接（账户、组合、sync_jobs 更新等）必须用校验后的标识符拼，值仍绑定参数。新增可插值的表/列时，先在 `ALLOWED_TABLE_COLUMNS` 登记。

### 2.4 外部 HTTP 基座 —— `http_client.py`

外呼第三方（行情/新闻/数据源）用 `get_shared_http_client()`，不要各自裸写 `urllib`/`requests`：

- 统一 timeout、指数退避重试、UA、非 2xx 错误（`HttpClientError`，带 `status_code`/`body`）。
- 有 `httpx` 时复用 `httpx.Client` keep-alive，无则回退 stdlib `urllib`。
- `httpx` 是**软依赖**（不在主 `dependencies`，只在 test extra）。若要把 keep-alive 设为生产硬要求，需按依赖变更流程审批。
- 自身有重试循环的调用方（如 LLM）应传 `retries=0`，避免双层重试。

**HTTP 基座豁免清单（2026-07-10 读码维追认·合法例外·非违例）**：以下三处刻意绕 `get_shared_http_client()`，架构师追认为合法，勿判绕行违例：① **health probe `_http_get_safe`**（`data_source_health_service.py`）——健康探测需测各源**真实端到端延迟**，走基座的连接复用/重试会掩盖真实 RTT，刻意裸连；② **tushare_client 自带传输层**（`tushare_client.py`）——tushare SDK 自带会话/传输，二次包基座无收益且破坏 SDK 契约；③ **llm_service 数据驱动 env 名**（模型/端点 env 名运行时按 provider 动态取，非固定 `settings` 字段）——属数据驱动动态配置，不收进静态 `settings`。（mootdx TCP 直连已在 §落地清单 A1 登。）

### 2.5 统一异常处理 —— `exceptions.py`（在 `main.py` 注册）

错误响应**契约逐字保持 FastAPI 默认 `{"detail": ...}`**（前端依赖），不要把错误统一改成 `error_response` 信封：

- `HTTPException` / `RequestValidationError`(422) / `LookupError`(404) / `LLMClientError`(400) → 全部 `{"detail": ...}`，状态码保持。
- `AppError`（领域异常，目前公开路由未用）→ `error_response()` 信封。
- 路由里**不要再手写** `try/except LookupError -> HTTPException(404, str(exc))`，交给全局处理器；但**非等价**的转换（如 `ValueError -> 400`、legacy `410`）仍需路由本地保留。

### 2.6 缓存 —— `cache.py`

- `get_or_set_json(key, producer, ttl_seconds)`；命中/未命中统计用 Redis `EVAL` 脚本一次往返完成（GET + hit/miss 计数 + expire），不支持 eval 的 client 回退 pipeline。
- **Redis 失败是带 TTL 的熔断、可自动恢复**（不是永久禁用）：失败后短期返回 None，冷却窗口过后自动重连。运行态暴露 `retry_after_seconds` + 最近错误。

### 2.7 LLM 客户端 —— `llm_client.py`

- `LLMClient.chat()` 走 2.4 的共享 HTTP 基座（连接复用），自身保留 `max_retries` 重试。
- **SSE/流式解析 `_parse_sse_response()` 是关键，改 LLM 客户端时务必保留**。

### 2.8 鉴权热路径 —— `main.py` 中间件

- `enforce_authentication` 是 `async` 中间件，内部 3 处同步 DB 鉴权查询（`auth_status` / `get_user_by_api_token` / `get_user_by_session_token`）**必须 `await run_in_threadpool(...)`**，不能直接在事件循环里同步查库。
- `auth_status()` 有 30s TTL 进程内缓存 + 主动失效（`bootstrap_admin`/`register_user`/`set_user_status` 处失效）；`enabled` 实时取并作缓存键。改鉴权时保持公开路径白名单、Bearer/Session 双方式、CSRF、scope 校验、`request.state.current_user` 不变。

### 2.9 仓储拆分 —— `repositories/timescale_store.py`

`timescale_store.py` 现在是薄壳（re-export）：`TimescaleHistoricalStore` 由 4 个 mixin（market / capital / validation / quote_write）经 MRO 组合，`TimescaleAnalyticsStore` 单独模块；共享 helper 在 `timescale_common.py`。对外仍 `from src.repositories.timescale_store import TimescaleHistoricalStore, TimescaleAnalyticsStore`，import 路径不变。

---

## 3. 能力域（VIBE-FUSION-001 融合后，移植代码与我方功能的落点）

> 详细执行级方案与逐子任务 review 原文见 `docs/archive/plans/ARCHIVE-PLANS-BACKEND-2026H2.md`(VIBE-FUSION-001 段)；本节只给「在哪、什么原则」。

### 3.1 量化域 —— `src/quant/`（纯计算，无 IO）

- `src/quant/factors/`：Alpha Zoo 移植（alpha101=101 / gtja191=191 / qlib158=154 / academic=6 = **452** 个真实因子，每个独立 `.py` 模块 = `__alpha_meta__` 元数据 + `compute(panel)→DataFrame`）。`base.py` 算子库**护栏是红线**：`delta/delay` 强制 `d≥1`、所有 `ts_*` 强制 `min_periods≥window`、无负 shift 算子、registry 拒 inf；`registry.py` 用 `ast.literal_eval` 读元数据、`importlib` 调真实 compute（不 `eval` 字符串）。许可证：qlib158 在仓库根 `NOTICE` 按 Apache-2.0 归属。
- `src/quant/backtest/`：回测三验证移植（`monte_carlo_test` / `bootstrap_sharpe_ci` / `walk_forward_analysis`，纯 numpy/scipy，固定 seed 可复现，对上游 golden 比对）。
- `src/quant/data_adapter.py`：**移植代码与库的唯一桥**——把 Timescale OHLCV 转成因子/回测要的 panel dict；移植代码保持纯函数 in/out，所有库访问/provenance/缓存在我方 service 包一层。
- `src/repositories/pit_data_repository.py`：历史指数成分/行业归属的唯一 PIT 读层。历史分析、回测、风险模型估计域必须用 `constituents_as_of(index_code, as_of)` / `industry_as_of(ts_code, as_of, level)` / `industries_as_of(...)`,严格 `in_date <= as_of < out_date`;禁止用 `stock_basic.sw_industry_l*` 或当前指数成分快照回填历史,避免幸存者偏差/前视。
- **收益口径两制并存(F5 修①·2026-07-10 裁 A)**:`daily_returns` 物化 = history-relative(LAG 按该股自身上一交易日·跨停牌);F5 日度回归消费(`load_fast_return_panels_between`)在**读取层**加连续交易日过滤(上一自身交易日==上一市场交易日·剔停牌跨日行)——两口径并存是设计、消费方按用途选,★禁在 `daily_returns` 本体加过滤反污染其他消费方。
- 对外：`GET /quant/factors`、`GET /quant/factors/{factor_id}/validation`（只读已存 validation stats，恒不计算/入队/写库）、`POST /quant/factors/bench`（显式异步重算，默认 `validation_only=true`；snapshot 写须显式 false；服务端 canonical 幂等 + Redis factor/window single-flight）、`POST /quant/backtest/runs` + `GET /quant/backtest/runs/{id}`（异步走 `/tasks/{id}`，回测前视纪律 `signal.shift(1)`，run_card 带 provenance）。

### 3.2 告警评估引擎 —— `alert_rule_service.py`（B2）

- 7 类 `rule_type`，按 `evaluation_status` 区分能力：`WIRED`（价格四类 + `DROP_BELOW_COST_PCT` 接 `account_positions.avg_cost` + `VALUATION_LOW_PCTL` 接 `daily_basic` 分位）可真触发；`MODELED_NOT_WIRED`（`MAJOR_NEGATIVE_EVENT`）创建即降级 `PAUSED`，不伪装可用。
- 评估走 Dramatiq 周期任务，价格用 mootdx 通达信 TCP 1 分钟口径（`price_basis="INTRADAY_1M"`），命中→`alert_triggers`→`action_queue`→通知（best-effort）。

### 3.3 其余能力域（落点速查）

- **决策卡/决策日志（B1）** `decision_journal_service.py`：承上(report/recommendation)启下(trade) 的对账对象，状态机见下；`position_pct` 为 0–1 小数（后端 `le=1` 校验）。
- **数据兜底（A1）** `repositories/mootdx_provider.py` + `services/mootdx_quote_service.py`：mootdx 为 TCP 直连（显式 socket timeout，不走 http_client），Tushare→mootdx 兜底并写 `data_source_health`。
- **交易画像（A4）** `trade_journal_service.py` + `_vendor/trade_journal_parsers.py`：多券商 CSV（GBK 降级）→ profile + 4 类纯规则偏差（带数值 evidence + 来源行号，不依赖 LLM）；上传文件**沙箱**到 `UPLOAD_ROOT/<user_id>/`，禁直传任意 `file_path`。
- **账户核算** `account_workspace_service.py`：仅记账/核算,绝不下单/转账/委托。成交 replay 使用券商/导入流水作为公司行为后的权威口径；本地 `adj_factors` 只用于价格连续性,不包含可安全拆分的送转比例/现金红利/除权会计事件,因此不得用它直接改持仓数量/成本/现金。若未来接入真实 corporate action 事件表,必须先防双重调整并保留 `broker_statement_authority` 边界。
- **新闻主题打标（B4）** `news_theme_service.py`：规则优先 / LLM 兜底（经 `LLMClient` 基座 + 显式超时 + 写 `external_call_audits`）；`/news` 仅**追加** `theme` 参数与 `title_cn/themes[]` 字段，`enrich_news_theme_fields` best-effort（表缺失不打挂 `/news`）。
- **主题/分组（B5）** `theme_service.py`：SYSTEM 只读 / USER 可改 + `parent_id` 层级；`/watchlist` 仅追加可选 `group_id`（`_UNSET` 哨兵保旧行为）。
- **候选池（B-1·迁移 082·方案甲/裁定 D-1）** `watchlist` 扩展为生命周期候选池：`stage VARCHAR(40) NOT NULL DEFAULT 'CANDIDATE'`（枚举 **CANDIDATE/VERIFYING/VERIFIED/DECIDED/HOLDING/ARCHIVED**，应用层枚举、非 DB enum）+ `source_ref_id VARCHAR(120) NULL`（异构引用：SCREENER 查询快照 id / EVENT event_id / THEME theme_id）+ `stage_changed_at TIMESTAMPTZ NOT NULL DEFAULT now()`。**允许流转**：`CANDIDATE→VERIFYING→VERIFIED→DECIDED→HOLDING→ARCHIVED`（服务端事件驱动，任一阶段可直接 `→ARCHIVED`；流转端点归 B-2）。`source` 列（023 `VARCHAR(80)` 非 enum、未 ALTER）允许值追加 **SCREENER/EVENT/THEME/TARGETED**（原 MANUAL 等保留）。**归档纪律（承重）**：`stage→'ARCHIVED'` **必须同时**把 `status` 置非 `'ACTIVE'`（置 `'ARCHIVED'`，区别于用户删除 `REMOVED`），释放 `uq_watchlist_owner_code`（`status='ACTIVE'` 偏唯一）、允许同股重新入池——单条 UPDATE 原子完成（`archive_watchlist_item`），禁两步分改；否则归档股永久占 uq。`GET /watchlist` 响应仍 `ApiEnvelope[list[WatchlistRow]]`（AO-3·不包 `{items,total}`）；存量行经 server_default 回填 `stage='CANDIDATE'`（D-1：曾研判过的可选回填 VERIFIED，v1 不强求）。
- **Polymarket 温度计（B3）** `macro_event_probability_service.py`：只读，固定 `disclaimer:"非投资依据"`，**绝不参与交易/决策**。
- **全史深度回补无统一 UI 入口 = 设计决策（2026-07-10·裁定·防重提）**：`catch-up`（`/admin/data-sync/catch-up/async`）只覆盖**近期缺口**；**跨域全史深度回补不提供统一按钮/路由**——需要时走 **C 型任务**（架构师出 spec + Codex real-env 执行 + `staging-verification-台账` 对账），分域 backfill 各走既有专用路由（`/market/backfill/async` 等）。据此裁定：`index_constituents_backfill`/`industry_pit_backfill`/`daily_backfill` 三任务 handler **无触发路由、判死删**（读码维二批·FE-HANDOFF-043 前端确认不建统一入口）。**勿再提「加个 backfill 按钮」**——今日已裁：统一深回补属 ops C 型任务、非 UI 能力。
- **北向资金实时/日级净买入端点已退役（2026-06-18）**：沪深交易所自 2024-05 起停止实时北向资金净买入披露，东财 push2his `kamt.kline` 仍滚动返回 `s2n` 日期但已假更新；取证样本显示 `2026-04-09..2026-06-18` 每日均为 `525188835.75,0.00,10400000.00`。因此后端删除 `/market/north-minute`、`north_minute_service.py` 与 `north_minute` 健康项，禁止继续把该序列当真实净买入口径。未来如需重建“北向/互联互通”能力，只能使用官方仍披露的口径（如 `hsgt_top10.amount` 成交额、成交总额、季度持股等）；净买入若来自非官方推导必须显式标注来源与限制，不在本次退役范围内补新能力。

### 3.4 决策卡状态机 + 核心新表关系

```mermaid
stateDiagram-v2
    [*] --> DRAFT
    DRAFT --> ACTIVE: 采纳研判
    ACTIVE --> QUEUED: 进待执行队列(B2)
    QUEUED --> FILLED: 成交回填
    ACTIVE --> EXPIRED: 过有效期未成交
    DRAFT --> ABANDONED: 废弃
    ACTIVE --> ABANDONED
    FILLED --> evaluated: 对账(胜率/依从度)
    evaluated --> [*]
```

```mermaid
erDiagram
    reports ||--o{ trade_plans : "继承 audit_id/citations"
    trade_plans ||--o| trades : "link-trade 回填"
    trade_plans ||--o{ action_queue : "source"
    alert_rules ||--o{ alert_triggers : ""
    alert_triggers ||--o{ action_queue : "source"
    themes ||--o{ theme_members : ""
    themes ||--o{ watchlist_groups : "可绑"
    watchlist_groups ||--o{ watchlist : "group_id"
    news_articles ||--o{ news_theme_tags : ""
    themes ||--o{ news_theme_tags : ""
```

> 迁移编号现真实 head 为 `20260709_092`。Alembic migrations 是表结构演进唯一权威；`src/infrastructure/schema.py` 仅保留为初始化/全量快照（**且仅测试 fixture 消费·非生产 init**·生产走 alembic）。新增/改表、列、索引、约束、Timescale policy 必须先走 Alembic 新 revision，再按需同步初始化快照。

### 3.5 2026H2 映射自动化主线 + 新闻/证据线（能力域落点）

> 「产业链映射」自动化闭环：**发现 → 影子验证 → 激活 → 证据上调 → 事件链 → 可见性 → 主题收养**。本节给「在哪 + 原则」；对外契约以 `CONTRACT-FINAL.md`(K-3/K-4/K-5) 为准，逐任务终态 + 真库门证据见 `docs/plans/BACKEND-MASTER.md` §四 与 `docs/audits/staging-verification-台账.md`。

- **映射生命周期 / 影子验证（C-0f）** `a_share_mappings.status` + `src/services/event_query/impacts.py`：`status` 四态 **PROPOSED（影子验证·不出前端）→ ACTIVE（激活可见）→ DEMOTED / ARCHIVED**（应用层枚举、非 DB enum）。写 impact 时 C-0f shadow filter 按 `metadata.mapping_status` 拦 PROPOSED 泄露；**可见性红线 = 仅 `status='ACTIVE'` 出前端**（K-4）。denylist 三层（board 输入级 exact/pattern · topic 名级 `topic_name_denied` · 复活门）拦风格/地域/一级市场垃圾进 topic 名空间（`config/concept_merger_config.py` + `services/ops/concept_merger_service.py`；地域板块用显式 31 省级行政区 exact 全集、`.+板块$` catch-all 已退役）。
- **事件研究验证（C-2）** `services/mapping_validation_service.py::validate_all_mappings` + `a_share_mappings.validation_stats`(JSONB·迁移 085)：event-study 跑 `ts_event_returns` 出 `{T+1:{n,mean_ret,t,consistency,verdict}, T+3:{...}, verdict_overall}`；扫全 mappings（legacy 在 scope）；态 `validated`/`decayed(not_significant)`/`insufficient`/`demoted`。K-4 投影主 horizon=T+1 缺则 T+3 fallback、带 `horizon` 字段防语义漂移。
- **成员证据流水线（C-1 · 五源）** `services/ops/mapping_evidence_service.py`（聚合·`EVIDENCE_REF_KEYS`）+ 四挂载源：`news_cooccurrence_service.py`（共现累积 ≥5·tier 0.6·**排 `MARKET_NOISE_SOURCES` 热榜/资金流噪**）/ `announcement_evidence_service.py`（公告实质提及·tier 0.65·**要求 `evidence_snippets` 非空 + 跳 value_tier=low / parse_status=metadata_only**）/ 互动易 investor_qa 确认（tier 0.8·LLM confirm + 强制引用硬门）/ ir_record 投资者关系活动表确认（tier 0.8·LLM confirm）。`evidence_refs` schema = `[{kind,ref_id,url,snippet,confidence_tier,observed_at}]`；`kind` 枚举 `investor_qa/ir_record/announcement_mention/news_cooccur`（K-4 实现真相·取代草案 qa/filing/report/concept/news）。**证据不撤回 = 护合法证据时效老化、不覆盖错误授予**（EVIDENCE-ANN-SUBSTANTIVE / COOCCUR-HOTLIST 按 bug 修带存量撤销）。
- **事件链端到端（C-3）** `workflows/event_driven_news_workflow.py` + `event_stock_impacts`：event→ts_code impact 写 `metadata.mapping_id`(+`mapping_status`)；多 affected-topic 命中同 stock = **一行选一**（候选 `ORDER BY topic ASC, relation_strength DESC` 首条赢·`_impact_exists(event,ts_code)` skip 其余；direct-news-link 先插则挡 mapping 链·其无 mapping_id 为设计内 null）。K-4 `/events/chains` 读 `metadata.mapping_id`（存量 legacy=null·契约 optional）。关联查询表 = canonical `event_stock_impacts`（AO-1 废止死表 `event_a_share_impacts`）。
- **主题自动生成 + 人工收养（C-4）** `services/news/theme_auto_propose_service.py`（子一）+ `services/ops/theme_service.py`（子二）：untagged news（排 `MARKET_NOISE_SOURCES`）按共享锚（concept board / A-1 实体·过 denylist）聚簇 → 门槛（`size≥5` + `distinct ts_code≥3` 拦单公司事件）→ DeepSeek `theme_auto_propose` 提议 `kind=AUTO`（确定性 evidence·prompt 锚显式）；**幂等三层** slug→cluster_key→全处理态 ledger `theme_auto_processed_clusters`（迁移 091）。子二 `POST /admin/themes/{id}/adopt`（AUTO→SYSTEM+ACTIVE·进打标·evidence 留痕）/`reject`（→ARCHIVED·拒=终态永不重提）·`Depends(admin_user)`·AUTO 泄露封闭（admin 唯一出口）。`themes.evidence` JSONB（迁移 090）。
- **映射可见性端点（K-4）** `GET /analytics/stocks/{ts_code}/chain-mappings` + `/events/chains` 补 `{mapping_id?,mapping_confidence?}`：仅 ACTIVE 可见；`validation_stats` 投影 `{sample_n←n, hit_ratio←consistency, t_stat←t, horizon}`（全缺则 null）；`evidence_refs` 投影 `{kind,ref_id,title?,url?,snippet?,confidence_tier?,observed_at?}`；消费档 `relation_strength ≥0.8 direct / ≥0.6 secondary`。契约 K-4【已上线,B-K4】。
- **待办分组端点（K-3）** `GET /action-queue?group_by=lifecycle` → `groups[{key,count,top[ActionItem×3]}]`：`VERIFY`（候选池 CANDIDATE 计数·虚拟组·伪 ActionItem `actionable:false`）/`REPORT`(REPORT_DONE 个股研判)/`EVENT`(EVENT_HIT)/`REVIEW`(REVIEW_DUE·T1/T3/T5/STOP 各一)/`ALERT`；EVENT_HIT priority 静态 高/中/低→50/100/150·幂等键 `(user_id,source_type,source_id)`。契约 K-3【已上线,B-3】。
- **定向新闻 + 行级强度档（A-3 + K-5 + NEWS-LINK）** `watchlist.source='TARGETED'` + `GET /news?ts_code=&match_method=targeted_fetch` + `NewsRow.matched_stocks[]`：**provenance（怎么发现）与 confidence（多可信）正交**——定向不进 confidence 档竞争；行级强度档从 `matched_stocks[{ts_code,name,relation_type,match_method,confidence}]` 取当前 ts_code 下 max confidence 套档（`≥0.9` 确定关联 / `≥0.85` 提及关联）；`matched_stocks` **恒数组**（无链=`[]` 非 null），三缺口路径（match_method/theme/空表 fallback）投影补齐、共享 `MATCHED_STOCKS_SUBQUERY` 片段（`services/news/news_relation_service.py`·show all links·聚合子查询禁 per-row N+1）。契约 K-5 + 变更登记。
- **盘前赛道要点（K-5 · sector_digests）** `workflows/premarket_workflow.py` `SectorDigestNode` → `reports.sections` JSON（迁移 044·无新迁移）：sector = `news_articles.sector_hint`（A-4 12 赛道 RSS·东财/巨潮无 hint）·门槛 N≥3·**窗口 = 上一交易日 15:00→生成时刻（`trade_calendar` 口径·覆盖周末）**·5.5 报告线批合成单 call（不进 `TASK_PROVIDER_OVERRIDE`）·**cites 硬校验**（幻觉 `news_id` 整条丢·确定性代码非 prompt）·空数组降级 + degraded 范式（LLM/解析/日历失败才 degraded·真无料=正常空）。契约 K-5。
- **概念板块落库（C-0b）** `services/ops/concept_merger_service.py` + `stock_concept_attributions`：东财/同花顺概念板成员（`_CONCEPT_SOURCES=eastmoney_slist/ths_f10_fallback`）→ 概念归属落库，供 C-0c LLM 归并成 topic（board-anchored 顺序累积·幂等锚在确定性 board/cluster 非 LLM 名）、C-4 聚簇锚复用。
- **指数分流（⑳）** `services/market/index_daily_service.py` + `ts_index_daily`：指数日线**分流独立表**（非 `daily`），默认 count 2000（腾讯 ≥3000 空返）；全库 code→交易所映射经 `code_to_ts_code`（`6/900→SH · 0/3/200→SZ · 4/8/920→BJ`；920 北交所段 / 900 沪 B 曾误落 `.SZ`·已修 + 数据回填）。

---

## 4. 后端编码约定（写代码前过一遍）

1. 路由保持同步 `def`；不要单独把某个路由改 `async`。
2. 查询用 §2.2 的 helper，别复制 `session_scope` 样板；`fetch_one` 注意多行风险。
3. 动态表名/列名一律过 §2.3 白名单；值用绑定参数；新可插值表/列先登记白名单。
4. 外呼第三方用 §2.4 HTTP 基座，必带显式超时。
5. 错误处理靠 §2.5 全局处理器，路由别重复写 `LookupError->404`；非等价转换才本地处理。保持 `{"detail": ...}` 契约。
6. 缓存绝不可炸主流程（best-effort）；Redis 不可用要能自动恢复。
7. 改鉴权/LLM 客户端，分别守住「中间件不阻塞事件循环」「保留 SSE 解析」两条铁律。
8. 池/超时等运行参数走 `settings` + `.env`，不要硬编码。
9. 改了行为就补/改测试；慢测/需真实 DB/Redis/外呼的测试打 `@pytest.mark.slow` 或 `@pytest.mark.integration`（默认快速集已排除这两类）。

---

## 5. 测试

- 默认快速集：`python -m pytest -q`（`pyproject.toml` 已默认 `-m 'not integration and not slow'`，秒级跑完）。
- 集成：`python -m pytest -q -m integration`（需本地 PostgreSQL/Redis 等）。
- 共享真实 DB 的测试**不要并行混跑**（会互相清理相同 `ts_code` 造成假失败）。

### 5.1 Python 依赖、锁文件与 Linux CI 可复现规则

- Python 3.11 后端以 `pyproject.toml + uv.lock` 为唯一依赖真相：前者声明直接依赖、extras、兼容边界与 resolver policy，后者记录完整解析。禁止另建长期 constraints/freeze、在 CI/Dockerfile 散写包版本，或用 sync 时自动 relock；`pyproject.toml` 与 lock 不一致必须由 `uv lock --check` fail closed。
- uv 工具链自身固定版本与来源：当前基线 `0.11.16`；CI 精确 pin，Docker 使用 review 记录的 linux/amd64 OCI digest，不得使用 `latest`。CI/开发执行 `uv sync --locked`，镜像先 `--no-install-project` 建第三方依赖层，复制业务源码后只安装项目本身，从而使 src-only 变化不失效依赖层。
- 当前兼容边界为 Python `>=3.11,<3.12`、FastAPI `>=0.136.3,<0.137`、Starlette `>=0.52.1,<0.53`、Pydantic `>=2.13.4,<2.14`、pytest `>=9.1.1,<9.2`；精确解析只落 `uv.lock`。升级框架必须重跑 route manifest、OpenAPI response-model 与 Bucket B 全门，不能把框架内部 `app.routes` 扁平表示当稳定 API。
- 开发、Linux CI 和生产镜像必须输出稳定排序的 resolved-version JSON并逐项对拍，CI/生产 profile 均运行 `uv pip check`；镜像另核 lock SHA、amd64、完整 OCI revision、冷/热/src-only 缓存证据。不得在 locked sync 后再用 pip/uv 临时补包。
- `mootdx 0.11.7` 的 httpx/tenacity 元数据与应用基座冲突，禁止继续 `--no-deps`、resolver override 后忽略 check、删 dist-info 或静默禁用 provider。只允许消费经审计的不可变兼容发行物：上游 Python 源码 byte-identical，仅修正未被 raw-TCP 路径消费的依赖元数据，并保留来源、许可证、artifact/source hash、SBOM 与构建 provenance；否则依赖锁任务保持 BLOCKED。
- redis-py 版本升级可能在连接握手发送 `CLIENT SETINFO`；最小 RESP stub 必须覆盖锁定版本的真实握手及 `ResponseError("unsupported")` 兼容行为，不能假设首包一定是业务命令。版本边界必须同时通过 cache/broker 的拒绝、no-response、slow trickle、pool wait、断连后丢弃 socket 与新 TCP 恢复门；禁止跳过握手或放宽 K-36 总 deadline。
- 测试不得含开发者绝对路径或角色 worktree 名；repo root 一律从测试文件 `Path(__file__).resolve()` 推导。需要 PostgreSQL 专属 SQL 的 migration 测试分两层：快速层用明确命名的等价夹具 + 静态 SQL 守卫，真实 SQL 只在带 `@pytest.mark.integration`、受 `TEST_DATABASE_URL` 总闸保护的 disposable PostgreSQL 执行；禁止为 SQLite 改已 apply migration。
- subprocess 生命周期测试可给 `Popen.wait()` 外层 harness 足够调度余量，但领域 drain deadline、elapsed 上限、TERM/KILL 顺序、数量和无僵尸断言不得放宽。外层 timeout 只负责避免测试框架抢先抛 `TimeoutExpired`，不能替代业务时序门。

---

## 6. 启动与可观测性

- `main.py` lifespan：先配线程池 → 把慢启动任务（`reconcile_stale_runs`、可能外呼 Tushare 的 `stock_metadata` 同步）放 daemon **后台线程**（不阻塞 ready）→ 注册并启动 scheduler。
- 启动步骤状态/耗时/结果写入 ops dashboard（`startup_runtime` 字段）；公开 `/health` 保持轻量 `{"status":"ok"}`。
- Dramatiq worker 必须与 uvicorn 分进程常驻。本文地启动：`docker compose up -d timescaledb redis minio` 后启动 API，再执行 `bash scripts/run_dramatiq_worker.sh`（等价于 `ASTOCK_WORKER_HEARTBEAT=1 ${PYTHON:-python3} -m dramatiq --processes ${DRAMATIQ_PROCESSES:-1} --threads ${DRAMATIQ_THREADS:-4} src.workers.tasks`）。生产用 systemd/supervisor/容器守护同一命令，崩溃即重启；不要只启 uvicorn。
- Ops dashboard 的 `worker` 段展示 Redis worker heartbeat、`task_runs` queued/running 深度和 `STALE_QUEUED_REDISPATCH` 积压，作为异步管线活性自检；worker 心跳只在 `ASTOCK_WORKER_HEARTBEAT=1` 的 Dramatiq 进程内开启，API 侧导入 actor 不会冒充 worker。
- Scheduler cron 采用数据库 slot 级补跑：跨日历边界只找不晚于 now 的最新合法 cron slot，grace 内执行、超界只记一条 `SKIPPED`，不回放更旧槽。自动槽是正确性水位，对外 `last_run_at` 仍表示最近真实完成时间；manual 运行更新展示时间但不占自动槽。日线关键链路目标为最新已闭合开市日，payload 按交易日历覆盖 `[最近已同步, target]` 的全部缺口；enrichment 目标取 `daily/daily_basic` 实际已齐的最小最新日。

---

## 7. 演进记录

- **2026-06-16 VIBE-FUSION-001 融合主线**（全部 DONE，逐 commit 上线）：P0 决策卡/预警(B1/B2) + A1 mootdx 兜底 + A2 Alpha Zoo 因子 + A3 回测三验证 + A4 交易画像 + B5 主题分组 + B4 新闻打标 + B3 Polymarket；A5/A6 延后。能力域见 §3，逐子任务 review 签字原文见 `docs/archive/plans/ARCHIVE-PLANS-BACKEND-2026H2.md`(VIBE-FUSION-001 段 §8–§14)。
- **2026-06-14 后端优化 P0–P3**（已合并 master，merge commit `f9eafbf`）：鉴权移出事件循环 + auth_status 缓存 + sessionmaker 单例 + 池对齐（401 热路径 QPS ↑约 6 倍 / p95 ↓89%）；查询 helper + SQL 白名单 + N+1 收敛；统一异常 + except 收紧 + HTTP 基座 + timescale_store 拆分；Redis 熔断 + 缓存少往返 + LLM 连接复用 + 启动去阻塞。完整诊断与逐任务执行/review 记录原文见 `docs/archive/plans/ARCHIVE-PLANS-BACKEND-2026H2.md`(BACKEND_OPTIMIZATION_PLAN / BACKEND_EXECUTION_CHECKLIST 段)。
- **2026-06-21 TENANT-ISOLATION-002 RLS 结构化隔离**（结构主体 DONE；生产 `RLS_ENFORCE` 灰度 DEFER 待上线开）：21 私有表 `user_id` NOT NULL（NULL 预检 fail-closed）；RLS policy 预埋；三角色 owner/runtime(NOBYPASSRLS)/job(BYPASSRLS)；contextvar+`SET LOCAL` 租户注入；系统行 nullable + `OR user_id IS NULL` + WITH CHECK 禁 runtime 伪系统写；dev 真切换六项验证绿。架构落点见 §2.1。详见 `active/TENANT-ISOLATION-002-*`、`docs/audits/tenant-isolation-002-*`。
- **2026-06-22 FACTOR-SCIENCE-001 因子准入 + 定权终局**（FS-PREP/FS-1b/FS-2/increment-1a/周期重研究 DONE；FS-3 待排）：FS-PREP **瞬态全量评估引擎**——不建 0.5-0.8TB 因子仓库，内存算因子值→`evaluate_factor_panel`(RM-full 中性化+market-excess+月度非重叠 t)→只落 ~461 行证据，因子值用完即弃。性能 **23.68h→~14.6min**，等价 `error_count=0`。去重后 **428 distinct → 0 zoo admit**，9 经济维度仅 `liquidity` 轻门 pass → 裁定**保留经济先验**(`MARKET_REGIME_BASE_FACTOR_WEIGHTS` 不变 + `evidence_status="validated_economic_prior"` + empty watchlist，等价 ≤1e-12)。后端 scheduler 已挂 `factor_science.periodic_research`，先过 `disclosure_date(end_date)` coverage 门，再跑 FS-PREP/去重/准入，只写证据；admit>0 才 WARN 交架构师 review，**绝不自动改权重**。详见 `active/FACTOR-SCIENCE-001-*`、`docs/audits/factor-science-001-*`。
- **2026-06-22 Tushare 批量拉取约定**：财报四表常规增量走 `*_vip(ann_date=...)` 全市场批量（`income_vip` / `balancesheet_vip` / `cashflow_vip` / `fina_indicator_vip`），`disclosure_date(end_date=报告期)` 用作覆盖率分母；日线家族(`daily`/`daily_basic`/`adj_factor`/moneyflow 等)走 by-date 全市场路径；只有单股按需/定向修复才逐股。旧的财报逐股陈旧度扫描与 adj_factor universe 逐股回填不得再作为常规路径。
- 后续待办见 `BACKEND_TODO.md`；已知问题见 `BACKEND_BUGS.md`；与前端的接口交接见 `FRONTEND_BACKEND_HANDOFF.md`。
