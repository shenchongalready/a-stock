# 后端 ↔ 前端交接文档

> 后端与前端之间的**单一交接通道**。两个方向都记在这里：
> - **前端 → 后端**（`BE-HANDOFF-*`）：前端发现的后端/API/数据阻塞，交后端处理；前端不绕路改后端、不用假数据掩盖。
> - **后端 → 前端**（`FE-HANDOFF-*`）：后端的契约变更、新增/废弃字段、需要前端配合的事项。
> 创建日期：2026-06-11　最近更新：2026-07-25。

## 前端 Cockpit 重构边界

本轮 `COCKPIT_REDESIGN_RESTRUCTURE_PLAN.md` 属于前端视觉身份和组件体系重构。

前端侧会处理：

- 页面视觉结构、组件、token、响应式、可访问性和前端性能。
- 后端离线或数据缺失时的 loading / empty / stale / partial / offline / error 表达。
- 使用现有 API 数据组合出 `MarketTape`、`SparkMetric`、`SignalStrip`、`MarketPulseGrid`、`EvidenceTimeline` 等前端组件。

前端侧不会处理：

- 修改后端代码。
- 修改现有 API 语义。
- 修改数据库、调度、采集、鉴权或 LLM 服务。
- 用前端假数据掩盖后端接口缺失或数据质量问题。

后续如果 cockpit 组件需要新增数据能力，会在本文新增 `BE-HANDOFF-*` 条目交给后端处理。

## 当前待后端确认

> **2026-07-25 后端架构师对账（以条目终态 + master 产物 + 真核台账交叉核）**：本文件不再把历史 `OPEN` 字样直接当当前任务。历史独立 BE-HANDOFF 已清零：BE-015/023/031 已随 K-32 真核 PASS 收口；BE-025/029 已随 K-30 收口，BE-030/033 已随 K-31 收口，BE-032 已随 `ALERT-RULE-INVARIANTS-R1` 收口，BE-038/039 已随 K-29 收口，**BE-040/041 已随 K-35 旁路微批真核收口，BE-042 已随 K-37 真核与 24h policy 观察收口**，均不另开后端代码车。BE-016②/020 已并入性能车族，BE-019 并入 `SIGNAL-EDGE`，只在 BACKEND-MASTER 根因总账计一次。**BE-014/021/024/027 的陈旧 OPEN 已销正**；BE-013 仅作历史汇总容器；**BE-028** 已由后端与前端消费及真核收口。**当前独立后端 HANDOFF 交付项为 1：BE-HANDOFF-043**；BE-041/042 的前端消费若排期，属前端 MASTER 自有任务，不重开后端项。

> **2026-07-25 前端对账**：前端任务只看 `FRONTEND-MASTER.md` 当前导航/条目，本文中 2026-06/07 的 `FE-HANDOFF-* OPEN/ACTION/PLANNED` 是契约交接历史，不得脱离 master 产物与真核终态重派。`BE-HANDOFF-025/029/030/033` 后端能力现已真核 PASS，零 Base64 multipart 上传、review cursor、ADMIN AUTO 候选消费及 Action Queue 同步锁/冲突刷新可由前端架构师分别排微车；`FE-HANDOFF-034/035` 已有后端能力、前端批 2/3 待 spec。旧 fidelity “五缺口”中 Shadow、市场宽度与沪深300 对标已交付；**账户因子归因现有展示和字段仍存在，同步重型 GET 的性能修法已回退；`ATTRIBUTION-SNAPSHOT-V1` Entry 已完成，但当前只放行后端内部 storage/worker/admin shadow，普通用户 GET/refresh 与 snapshot 元数据仍未上线，前端继续 HOLD，见 `FE-HANDOFF-029`**。组合容量继续保持 `DEFERRED / BLOCKED BY CALIBRATION AND CONTRACT`，见 `BE-HANDOFF-013⑤`、`FE-HANDOFF-024` 与 BACKEND-MASTER `BE-CAPACITY-ACTIVATION`；两项不得混名或互相冒充完成。

### BE-HANDOFF-040 · 确定性 API route manifest（前端 URL 守卫前置）

- **状态**：CLOSED / K-35 旁路微批 PASS（2026-07-22）；归 `API-ROUTE-MANIFEST-001`，不并入业务 API/数据库车。
- **问题**：现有 `web/src/api/msw/audit-reconcile.test.ts` 只能核 fixture↔zod shape，无法发现 hook 写了不存在的 URL、方法错位或宽 MSW 掩盖真实 404/405。历史“296 条”与本次调查“299 对”都只是执行时快照；route 数不得写死为生成器、测试或公开契约。
- **交付物**：后端在中立路径提交 `contracts/api-route-manifest.json`，固定形为 `{ "schema_version": 1, "routes": [{ "method": "GET", "path": "/.../{param}" }] }`。只收 `src.api.router.router` 中真实 `APIRoute` 的 `GET/POST/PUT/PATCH/DELETE`；排除 `HEAD/OPTIONS`、FastAPI docs/openapi 内建路由，不新增运行时 HTTP 端点，不含生成时间、git SHA、鉴权实现、handler 名或其他环境元数据。
- **确定性生成**：`scripts/export_api_route_manifest.py` 从真实路由注册表生成，按 `path,method` 稳定排序，重复 method/path、非法方法、非 `/` 起始路径必须 fail closed；提供显式 `--write` 与只读 `--check`，默认/CI 校验不得悄悄改文件。生成不得 import `src.main`、启动 scheduler、连数据库/Redis/MinIO 或依赖当前工作目录。
- **后端门**：artifact 与实时 router 精确 byte/对象对拍；连续生成幂等；`--check` 在同形时 0、篡改/新增/删除/方法变化时非 0且不写盘；实时全量对必须唯一但不得断言固定条数。跑专项、`tests/test_api_contracts.py`、全量 unit 与 `git diff --check`。后端 ff 后无需服务/真库重启，只需从最新 master 复跑 `--check`。
- **前端消费**：后端 ff 后启 `FE-ROUTE-MANIFEST-026A`。前端通过 TypeScript AST 扫生产 `api.get/post/put/patch/del`（`del→DELETE`）调用，将模板变量与后端 `{param}` 归一为同一动态段后做 method+path 单向包含核；无法静态解析的表达式必须显式小白名单并写原因，禁止 regex 猜 URL、禁止要求每个后端 route 都有前端消费者。guard helper 放 test-support，生产代码不得反向 import；`web/src/api/client.ts` 是唯一直接 transport owner，其他生产 `fetch/XMLHttpRequest/axios` 必须 fail closed 或进入逐项具名有限白名单，不能静默漏核。宽 MSW、fixture 标签及 query 参数不得影响路由匹配。
- **终态证据**：实际 `master@1871d693` 上仓库根/外部 cwd `--check` 均为 0，artifact 与动态生成 byte-identical，五类漂移负门均非 0 且零写盘。`FE-ROUTE-MANIFEST-026A` 已完成 AST 单向核并合批真核 PASS，该跨端链已收口。

### BE-HANDOFF-041 · 盘前 latest fallback 未比较系统/个人历史报告新旧

- **状态**：BACKEND CLOSED / K-35 旁路微批 PASS（2026-07-22）；仅修单一根因，不并入报告生成、scheduler、缓存或列表分页任务。
- **真实问题**：`latest_premarket_report()` 当前固定执行“上海当天个人报告 → 最新系统报告 → 个人旧报告”。个人报告不是当天时，只要系统报告存在就无条件返回系统行，不比较两者 `generated_at`；系统查询还按 `created_at DESC` 排序。生产反例为最新系统报告 `07-17`、最新个人报告 `07-21`，端点仍返回较旧系统报告。现有 `test_scope_stale_user_report_prefers_fresh_system` 只覆盖“旧个人 + 新系统”，没有覆盖反向，且 `CONTRACT-FINAL` 仍固化旧三级顺序。
- **选择规则**：①显式上海自然日的当天个人报告最高优先；②否则分别取得同账户/属主过滤后的最新个人历史报告与最新非 RETRACTED 系统报告，按规范化 `generated_at` 选择更新者；同一瞬时刻固定 user 胜 system，有效时间胜非法/缺失，两边均非法仍固定 user；③系统自身按 `generated_at DESC,id DESC`，不再按 `created_at`；④两边都缺才 404。aware 时间转上海，naive 按历史上海墙钟，四进程 TZ 结果须一致。
- **公开契约**：latest additive 返回 `freshness:{status:"fresh"|"stale"|"unknown",report_date:string|null,stale_days:int|null}`。日期优先合法 `report_dates.report_date`，否则用 `generated_at` 上海日期；等于今日 fresh/0，早于今日 stale/自然日差，未来/缺失/非法 unknown/null。过期报告继续展示并保留 `scope`，禁止补造今日日期。后端 `CONTRACT-FINAL` 已先行锁定；前端后续只消费该字段，不另算第二套阈值。
- **验收门**：覆盖当天个人优先、新个人胜旧系统、新系统胜旧个人、同刻 tie、非法时间、单边缺失、双边过期、RETRACTED、account/tenant 隔离与四进程时区；选择查询有界且无 N+1，HTTP 旧字段默认兼容。后端 ff + 真核 PASS 后，前端再开单向消费微车。
- **终态证据**：实际 `master@1871d693` 上当天 user 短路 2 SQL，其余最多 3 SQL；新旧候选、同刻 tie、竞态、RETRACTED、account/tenant、单边/双缺、fresh/stale/unknown 与四进程时区均 PASS，HTTP/OpenAPI 旧字段零漂移。后端项已收口；前端若消费 `freshness` 由 `FRONTEND-MASTER` 单独立项，不反向把本项改回 OPEN。

### BE-HANDOFF-042 · 账户 CSV 导入复活与手工成交软撤销

- **状态**：BACKEND CLOSED / K-37 PASS（2026-07-24）。前端是否恢复 CSV 入口与成交撤销交互由 FRONTEND-MASTER 另行排期；本条不再占后端代码车。
- **CSV 裁定**：账户初始建账/券商历史成交导入选择复活，恢复五个旧 method/path：`POST /investment-accounts/{account_id}/imports`、`GET /investment-accounts/imports`、`GET /investment-accounts/imports/{batch_id}/rows`、`POST /investment-accounts/imports/{batch_id}/confirm`、`POST /investment-accounts/imports/{batch_id}/revert`。这与 `/trade-journal/analyze` 的复盘分析是两个产品能力，前端不得互相冒充或把 trade-journal TaskRun 当账户成交已经入账。
- **上传形态**：推荐 multipart 单文件，支持 CSV/XLSX/XLS，20 MiB/100,000 行上限；旧 JSON 兼容径只可引用当前用户 account-import 沙箱。前端不得发任意本机路径、Base64 整文件或自行补日期/方向。preview row 的 `READY|DUPLICATE|INVALID` 与 batch 的 `PREVIEW|CONFIRMED|PARTIAL_CONFIRMED|REVERTED` 均以服务端真值展示；INVALID 原因可行动但不包含内部异常。
- **确认/撤回**：confirm 成功表示成交与账户 positions/cash/realized-PnL 已在同一事务提交；revert 成功表示 imported trades、rows/batch 与账户重放同一事务完成。重复调用是幂等 200，不应重复 toast 成“又导入一批”。前端应先展示 preview 统计与逐行状态，再由用户显式确认；PARTIAL 不得显示为全量成功。
- **手工成交状态图**：新增 `POST /investment-accounts/{account_id}/trades/{trade_id}/revert`，body `{reason}`。手工成交不支持 PUT/硬删除/原地改值；更正流程为“撤销错误成交 → 通过既有新增成交表单录入正确值”。首次响应 `reverted=true`，重放为 `false`；导入成交逐笔撤销返回 409 `IMPORTED_TRADE_REQUIRES_BATCH_REVERT`，前端引导到对应 batch，不自动绕过。
- **读取**：`GET /investment-accounts/trades` 默认仍只返回 ACTIVE；审计/历史视图可显式传 `include_reverted=true`。row additive `status/updated_at`；REVERTED 必须用明确撤销态，不可按普通成交计入汇总，也不可提供“恢复 ACTIVE”。原交易与 review/plan 历史引用继续可追溯。
- **前端后续门**：后端 K-37 真核 PASS 后，另在 FRONTEND-MASTER 开单向消费车，覆盖 multipart 上传进度/413、preview 五态、部分确认、batch 撤销、手工撤销 reason、导入成交 409、属主 404、重复提交幂等、刷新后 positions/cash 对账。不得在本后端批中顺手改 `web/`。

### BE-HANDOFF-043 · 账户列表可信估值对象

- **状态**：BACKEND SPEC LOCKED / FRONTEND HOLD（K-38，2026-07-25）。用户已裁定方案 A；后端先实现并真核，前端不得提前用旧顶层 `market_value` 模拟新估值。
- **兼容边界**：`GET /investment-accounts` 的信封、账户顺序和旧字段不变；顶层 `market_value` 继续是持久化 ACTIVE position 汇总。每个账户 additive 新增封闭 `valuation={market_value,total_assets,as_of,freshness,coverage,status,basis}`；`basis` 固定 `latest_bounded_quote`，`status` 为 `complete|partial|unavailable`，`freshness` 为 `fresh|stale|unknown`，`coverage` 为 `0..1`，`as_of` 为带时区 RFC 3339 或 null。
- **诚实语义**：后端只对当前用户 ACTIVE 正数量持仓做一次有界批量重估。全覆盖才返回完整 `valuation.market_value/total_assets`；部分或零覆盖两值均为 null，不返回部分和，不以持久值或默认价补齐。全覆盖但停牌/价格早于最新已收盘上海交易日时保留完整数值并标 stale；空持仓固定 `0/cash_balance/coverage=1/status=complete/freshness=unknown/as_of=null`。
- **前端消费**：后续列表市值与总资产以 `valuation` 为准，`partial/unavailable/stale`、coverage 和 as-of 必须可见；null 显示缺失态而不是 0。兼容期顶层 `market_value` 只能标作 legacy persisted value，不得与 `valuation` 混算或静默切换。前端不另算 freshness，不逐账户拉持仓/行情。
- **发布门**：后端须先过属主隔离、1/10/100 户常数 SQL、full/partial/unavailable/stale/empty/合法零、OpenAPI 闭包与旧字段兼容门，再由 Codex-DB 在合并后的 master 做 disposable PostgreSQL、隔离 HTTP、EXPLAIN/temp/延迟与逐字段 oracle 真核。后端 PASS 后才在 FRONTEND-MASTER 另开单向消费车。

### BE-HANDOFF-001 本地 API 服务未运行导致前端数据为空

- 状态：CLOSED
- 关闭日期：2026-06-16
- 发现位置：
  - Vite dev server：`http://127.0.0.1:5173/`
  - 后端代理目标：`127.0.0.1:8000`
- 现象：
  - 前端页面可正常构建和渲染，但运行态会出现 Vite proxy `ECONNREFUSED 127.0.0.1:8000`。
  - Dashboard / Stock / News 等页面因此显示加载、空态或“等待数据”。
- 已观察到的接口：
  - `/health`
  - `/meta`
  - `/analytics/portfolio/overview?realtime=true`
  - `/investment-accounts/positions?realtime=true`
  - `/news/holdings?limit=50`
  - `/scheduler/runs?limit=8`
  - `/hot/stocks?hot_type=hour&list_type=normal&limit=20`
  - `/market/industry-fund-flow?page_size=15`
  - `/market/dragon-tiger?days_back=5&page_size=10`
- 前端处理：
  - 已保留前端空态/加载态，不修改 API 约定。
  - 浏览器验证只判定前端渲染、布局和 console error；代理连接失败记录为后端运行态问题。
- 期望后端处理：
  - 启动或修复本地后端服务，使 `127.0.0.1:8000/health` 可访问。
  - 确认 Vite proxy 目标与后端实际端口一致。
- 后端处理结果：
  - 依赖启动命令：`docker compose up -d timescaledb redis minio`；确认 `a-stock-timescaledb`、`a-stock-redis`、`a-stock-minio` 均为 `Running (healthy)`。
  - API 启动命令：`.venv/bin/python -m uvicorn src.main:app --reload --host 127.0.0.1 --port 8000`。
  - 绑定端口：`127.0.0.1:8000`，与当前 Vite proxy 目标一致，后端侧无需改端口。
  - `/health` 验证：`HTTP 200 {"success":true,"message":"ok","data":{"status":"ok"}}`，有效健康状态为 `data.status="ok"`。
  - 启动 / scheduler 观察：uvicorn 日志显示 `Application startup complete`、`scheduler loop started`；`reconcile_stale_runs` 与 `stock_metadata_startup_check` 已后台执行并 completed。未登录访问 `/scheduler/runs?limit=8` 返回 `401 {"detail":"authentication required"}`，属受保护运维接口的预期行为，不是启动异常。

### BE-HANDOFF-002 个股研判报告缺少按标的过滤和结构化段落元数据

- 状态：CLOSED
- 发现日期：2026-06-13
- 关闭日期：2026-06-16
- 前端来源：`web/PAGESPEC.md` Symbol 资金/证据区
- 发现位置：
  - 页面：`/s/:code`
  - 前端组件：`web/src/pages/stock/SymbolVerdictReport.tsx`
  - 当前接口：`GET /reports`、`GET /reports/{id}`、`POST /stocks/{ts_code}/analyze/async`
- 现象：
  - `GET /reports` 当前只支持 `report_type/account_id/portfolio_id/status/limit`,不支持 `ts_code` 或 `symbol` 精确过滤。
  - 个股页需要读取当前标的的最近一份 `stock_analysis` 报告,前端只能临时按报告标题中的 `ts_code` 匹配。
  - `GET /reports/{id}` 当前返回 Markdown 正文,但没有结构化暴露 `sections/citations/confidence/model/audit_id/external_audit_id/missing_sections`。
  - 后端 Markdown 内部会写入 LLM 状态、模型、审计 ID 和九段模板验收,前端目前只能从 Markdown 解析这些事实。
- 前端处理：
  - 不改后端代码。
  - 不展示无来源 AI 断言,每段内容引用报告记录本身。
  - 置信度无法解析时显示未知,不伪造百分比。
  - 没有匹配报告时显示真实空态并允许发起异步分析。
- 期望后端处理：
  - `GET /reports` 增加 `ts_code` 过滤,至少覆盖 `report_type=stock_analysis`。
  - `GET /reports/{id}` 或新增报告详情模型返回结构化字段：
    - `subject_ts_code`
    - `sections[]`：`key/title/content/status/missing_reason`
    - `citations[]`：来源类型、标题、URL 或 object asset id、时间、置信度
    - `confidence`
    - `model`
    - `audit_id`
    - `external_audit_id`
    - `missing_sections`
  - 异步任务完成后的 result 中返回新报告 `report_id`,方便前端精准刷新。
- 后端处理结果：
  - `GET /reports?report_type=stock_analysis&ts_code=000001.SZ` 已按 `report_documents.subject_ts_code` 精确过滤；不传 `ts_code` 时旧列表行为不变。
  - `GET /reports/{id}` 在原有 Markdown 字段基础上追加：
    ```json
    {
      "subject_ts_code": "000001.SZ",
      "sections": [
        {"key": "current_conclusion", "title": "当前结论", "content": "持有", "status": "ok", "missing_reason": null},
        {"key": "data_gaps", "title": "数据缺口", "content": "N/A", "status": "missing", "missing_reason": "LLM output missing required section; system auto-filled N/A"}
      ],
      "citations": [{"source_type": "market_data", "title": "000001.SZ daily quote and valuation inputs", "url": null, "object_asset_id": null, "time": "2026-06-16", "confidence": null}],
      "confidence": null,
      "model": "gpt-*",
      "audit_id": "llm_calls.id",
      "external_audit_id": "external_call_audits.id",
      "missing_sections": ["数据缺口"]
    }
    ```
  - 结构化字段由报告生成链路写入 `reports/report_documents`，详情读取不反解 Markdown；旧报告无结构化记录时返回九段模板 `status="missing"` 与明确 `missing_reason`。
  - `POST /stocks/{ts_code}/analyze/async` 对应任务完成后的 `result.report_id` 已返回用户侧 `/reports/{id}` 可直接读取的 `report_documents.id`，并保留 `legacy_report_id`。

### BE-HANDOFF-003 个股资金证据缺少本股龙虎榜专用查询

- 状态：CLOSED
- 发现日期：2026-06-13
- 关闭日期：2026-06-16
- 前端来源：`web/PAGESPEC.md` Symbol 研判区
- 发现位置：
  - 页面：`/s/:code`
  - 前端组件：`web/src/pages/stock/evidence/CapitalEvidencePanel.tsx`
  - 当前接口：`GET /market/dragon-tiger?days_back=&page_size=`
- 现象：
  - 个股资金证据页需要展示当前标的的龙虎榜历史。
  - 当前龙虎榜接口返回全市场分页列表,没有 `ts_code` 过滤参数。
  - 前端目前只能请求较大的 `page_size` 后在浏览器侧按 `ts_code` 过滤,可能漏掉较早或分页外的本股记录。
- 前端处理：
  - 不伪造龙虎榜数据。
  - 只展示全市场返回结果中真实匹配当前 `ts_code` 的记录。
  - 未匹配时显示“近期未进入龙虎榜”空态。
- 期望后端处理：
  - `GET /market/dragon-tiger` 增加 `ts_code` 参数,或新增 `GET /market/dragon-tiger/{ts_code}`。
  - 返回本股历史列表、`fetched_at`、数据源和分页信息。
- 后端处理结果：
  - `GET /market/dragon-tiger?ts_code=000001.SZ&days_back=30&page_size=20&offset=0` 已支持按股查询；不传 `ts_code` 时仍走旧全市场行为。
  - 按股查询读取 `ts_dragon_tiger_details`，SQL 使用绑定参数 `:ts_code/:start/:end`，分页走 `fetch_page`。
  - 响应字段：`items[]/total/limit/offset/ts_code/trade_date/fetched_at/provider/source/source_quality`；空态返回 `items=[]/total=0/source_quality="empty_cache"`。
  - 快速测试：`tests/test_be_handoff_003_dragon_tiger.py` 覆盖按股过滤命中与空态。

### BE-HANDOFF-004 指数分时图缺少分钟行情端点

- 状态：CLOSED（2026-06-16：`GET /quote/intraday/{ts_code}` 已存在；分时点已补 `amount` 字段，覆盖主要指数。）
- 发现日期：2026-06-14
- 前端来源：
  - `docs/frontend/FRONTEND_TODO.md` 的 `FE-BLOCKED-001`
  - 已归档来源：FIX_PASS_1.md(2026-06 前端整合期,原文见 git 历史)
- 现象：
  - Today / Market 需要展示大盘指数的盘中分钟走势。
  - 当前前端只能使用已有指数/行情数据表达近 30 日或摘要趋势，不能冒充分时行情。
- 前端处理：
  - 不伪造分钟线。
  - 后端就绪前保留真实可得的趋势、报价、更新时间与空态/降级说明。
- 后端处理结果：
  - 已提供 `GET /quote/intraday/{ts_code}`，覆盖上证、深证、创业板等主要指数。
  - 返回当前交易日与上一交易日分钟点：`time`、`price`、`avg_price`、`volume`、`amount`；外层返回 `prev_close`、`source`、`fetched_at`。
  - 无 `session` 参数；前端可从 `today_points` / `previous_points` 中按时段自行截取。

### BE-HANDOFF-005 请把 A2/A3/A4 量化能力的前端契约纳入交接通道

- 状态：**CLOSED**（2026-07-01·A2/A3/A4 端点全上线并前端消费:A2 `POST /quant/factors/bench`✓、A3 `POST /quant/backtest/runs`+历史列表✓[见 BE-HANDOFF-008]、A4 `POST /trade-journal/analyze`✓;前端面向契约见 `FE-HANDOFF-003`）
- 发现日期：2026-06-15
- 前端来源：`web/PAGESPEC.md` Studio/Portfolio 量化与交易画像能力;历史交付见 git log
- 背景：`FE-HANDOFF-002` 已把 **B1–B5** 契约纳入本交接通道,前端据此对齐了页面规格。但 **A2（Alpha Zoo 因子 IC/IR）/ A3（升级回测 MC·Bootstrap·Walk-Forward）/ A4（Trade Journal 行为偏差画像）** 的前端面向契约目前只在后端计划 `VIBE-FUSION-001-vibe-fusion-backend.md` §3.1 内,未进本交接通道。前端 C4 三块(Studio 因子/回测、Portfolio 复盘偏差画像)需要稳定契约引用才能定稿规格。
- 已从后端计划 §3.1 读到的端点(供确认,**非前端臆造**):
  - A2：`GET /quant/factors`（目录）、`POST /quant/factors/bench`（按 alpha 跑 IC/IR,异步,写 `ts_factor_snapshots` + `factor_validation_daily_stats`),并复用既有 `GET /analytics/stocks/{ts_code}/factor-history-summary`。
  - A3：`POST /quant/backtest/runs`（异步）、`GET /quant/backtest/runs/{id}`,返回 MC p-value / Bootstrap Sharpe CI / Walk-Forward 一致性 + `run_card` provenance。
  - A4：`POST /trade-journal/analyze`（上传券商导出 → 画像 + 4 类偏差,结论挂来源行号 + 数值证据,可落 `trade_reviews`)。
- 前端处理：
  - 端点上线前 C4 走真实空态/降级,不伪造曲线/指标。
  - 因子 IC/IR、回测置信带一律 `SuperChart`,不引 recharts。
- 期望后端处理：
  - 在本文新增 `FE-HANDOFF-*`（或扩展 `FE-HANDOFF-002`）把 A2/A3/A4 的**前端面向字段**写定:因子目录字段(名/类别/RankIC/IR/覆盖度/护栏状态)、`bench` 结果与 IC 时序结构、回测 run 的 CI/WF 字段形状、偏差画像的指标/严重度/证据/来源结构。
  - 确认异步任务的轮询/结果端点形状与既有 `/tasks/{id}` 模式一致,便于前端复用 `AgentRunTimeline`。

### BE-HANDOFF-006 B2 三类 `rule_type` 暂未接入评估,ACTIVE 被降级为 PAUSED

- 状态:**CLOSED**（2026-06-16 已按后端架构师裁定落地：`DROP_BELOW_COST_PCT`/`VALUATION_LOW_PCTL` 接入评估并转 `WIRED`；2026-06-16 `EVENT-SEVERITY-001` 追加闭环 `MAJOR_NEGATIVE_EVENT` 严重度评分并转 `WIRED`，ACTIVE 不再强制 `PAUSED`；规则对象/列表返回 `evaluation_status`。）
- 裁定（后端架构师）：
  - **接评估(转 `WIRED`)**：`DROP_BELOW_COST_PCT`(数据就绪 `account_positions.avg_cost DECIMAL(20,4)`,低成本)、`VALUATION_LOW_PCTL`(数据就绪 `daily_basic.pe/pe_ttm/pb`,接分位评估)。
  - **后续单项已闭环(转 `WIRED`)**：`MAJOR_NEGATIVE_EVENT`——`EVENT-SEVERITY-001` 已定严重度口径：逐股事件影响 `severity = 负面门 × level_weight × final_confidence`，命中 `severity>=threshold` 且在 `lookback_days` 内才触发；snapshot 带事件证据与 `event_source_links` 引用。
  - **契约结构化**：B2 规则对象/列表加 `evaluation_status: WIRED | MODELED_NOT_WIRED`(见 `FE-HANDOFF-002·B2`),前端按字段渲染能力,不读 `unsupported_reason` 猜;以后接通一类只改该字段。
- 发现日期:2026-06-16
- 前端任务:`FE-P9-004`(Discover 机会清单 / 埋伏位)
- 发现位置:后端 `src/services/alert_rule_service.py:32` `UNSUPPORTED_ACTIVE_RULE_TYPES`
- 原现象（已关闭前）:
  - `FE-HANDOFF-002·B2` 把 7 类 `rule_type` 列为可用,但后端实现对以下 3 类的 `ACTIVE` 请求强制落为 `PAUSED` 并在 `params.unsupported_reason` 写原因:
    - `DROP_BELOW_COST_PCT`(未接 `account_positions` 成本评估)
    - `VALUATION_LOW_PCTL`(未接 `daily_basic` 估值分位评估)
    - `MAJOR_NEGATIVE_EVENT`(未接事件影响评估)
  - 即当时契约面 7 类齐备,实现面仅价格类(`PRICE_REACH_BUY/SELL`、`STOP_LOSS`、`TAKE_PROFIT`)真正可触发。
- 原前端处理(已落地,不伪造):
  - 这 3 类规则可创建,但前端按后端返回的 `status=PAUSED` + `params.unsupported_reason` 显示「待后端评估」,不前端自判命中、不造假触发。
  - 距买点优先用后端 `last_distance_pct`,无则按 `/quote/realtime` 兜底。
- 后端处理结果:
  - `DROP_BELOW_COST_PCT`：评估器读取 `account_positions.avg_cost`，按 `params.cost_pct` 归一到 0–1 后计算「现价较成本跌幅」并触发。
  - `VALUATION_LOW_PCTL`：评估器读取 `ts_daily_basic.pe_ttm/pe/pb`，按 `params.pctl_window` 计算当前估值分位，满足 `<= params.pctl_threshold` 时触发。
  - `MAJOR_NEGATIVE_EVENT`：`EVENT-SEVERITY-001` 已接入逐股事件严重度评估，`evaluation_status=WIRED`，请求 `ACTIVE` 不再降级；命中后写 `alert_triggers`、`action_queue`、通知，并在 `snapshot.evaluation` 内带 `matched_event/citations/candidates/calibration`。
  - `GET /alert-rules` 列表与规则对象均返回 `evaluation_status`，前端按字段渲染能力。

### BE-HANDOFF-007 A2 因子 bench 结果缺 `ir` / `win_rate`(契约 vs 实现)

- 状态:CLOSED
- 发现日期:2026-06-16
- 关闭日期:2026-06-16
- 前端任务:`FE-P9-007`(Studio 因子 IC/IR)
- 发现位置:后端 `src/services/factor_zoo_service.py:131-143`(每因子结果 dict)
- 现象:
  - `FE-HANDOFF-003·A2` 约定 `POST /quant/factors/bench` 的 `result.factors[]` 每项含 `ic_mean/rank_ic_mean/ir/top_bottom_spread/win_rate/sample_size/window` + `ic_series`。
  - 实现实际只产出 `id/zoo/snapshots_written/validation_rows_written/ic_mean/rank_ic_mean/top_bottom_spread/sample_size/ic_series`——**缺 `ir` 与 `win_rate`**(`window` 可由结果顶层 `window_days` 取,前端已用,不算缺)。
- 前端处理(已落地,不伪造):
  - `ir`/`win_rate` 缺失时显示「未知」并标 partial,**不前端补算**(IR=IC 均值/IC 标准差、胜率需后端口径,前端算等于造数据)。
- 后端处理结果:
  - `run_factor_bench` 每因子结果已补 `ir`、`win_rate`、`window`。
  - `ir = mean(ic) / sample_std(ic)`；有效 IC 样本 `<2` 或标准差为 0 时返回 `None`。
  - `win_rate = count(spread > 0) / 有效 spread 天数`，与 `factor_history_summary.positive_spread_ratio` 口径一致；空集返回 `None`。
  - 快速测试新增 `test_vibe_fusion_a2_factor_bench_returns_ir_win_rate_and_window`，钉住 bench 结果含字段且零方差 `ir=None`。

### BE-HANDOFF-008 A3 回测历史列表与净值置信带字段缺口

- 状态:**CLOSED**(2026-07-01·合 `596b29c`)——列表端点 `GET /quant/backtest/runs?ts_code=&status=&limit=&offset=` 上线(分页 `{rows,total,limit,offset}` + 15 摘要字段);净值置信带**收敛为 Bootstrap Sharpe CI**(引擎不产逐点带、见下裁定);真·逐点带留 backlog `BACKTEST-EQUITY-BAND-001`。10 单测、0 回归。
- 发现日期:2026-06-16
- 前端任务:`FE-P9-008`(Studio 升级回测 CI/Walk-Forward)
- 发现位置:
  - 后端 `src/api/quant_routes.py` 仅有 `POST /quant/backtest/runs` 与 `GET /quant/backtest/runs/{run_id}`,未见 `GET /quant/backtest/runs?ts_code=&status=` 路由。
  - 后端 `src/services/quant_backtest_service.py:_contract_validation_fields` 返回 `bootstrap_sharpe_ci:{lo,hi,confidence}`,这是 Sharpe 的标量置信区间,不是 `equity_curve` 每个点的上下带。
- 现象:
  - `FE-HANDOFF-003·A3` 约定历史列表 `GET /quant/backtest/runs?ts_code=&status=`;当前前端若调用会与 `/{run_id}` 路由冲突/404,因此本轮未渲染历史列表,避免假接口错误态污染主流程。
  - 前端规格要求「净值 + 置信带」,但实现只提供 `equity_curve[]:{date,equity,drawdown?}` 与 scalar `bootstrap_sharpe_ci`;前端无法凭 Sharpe CI 反推每个日期的净值 band,否则会伪造统计口径。
- 前端处理(已落地,不伪造):
  - 回测主流程使用 `POST /quant/backtest/runs` → `GET /tasks/{id}` → `GET /quant/backtest/runs/{run_id|task_id}`。
  - `bootstrap_sharpe_ci` 仅用于结论和指标展示;净值图只画真实 `equity_curve` 与 `drawdown`;Walk-Forward 分段走 `walk_forward.windows[]` 的真实 `sharpe/return`。
  - 历史列表入口暂不调用未实现路由。
- 期望后端处理:
  - 增加 `GET /quant/backtest/runs?ts_code=&status=&limit=&offset=` 历史列表,返回分页 `{rows,total,limit,offset}` 与每行摘要字段。
  - 如仍要求前端画净值置信带,请提供逐点 band 字段,例如 `equity_curve[]:{date,equity,drawdown,band_lo,band_hi}` 或独立 `equity_band[]:{date,lo,hi,confidence,method}`;否则把 A3 前端契约文字从「净值置信带」收敛为「Bootstrap Sharpe CI」。
- **架构师裁定(2026-07-01·收敛 band + 建列表端点·派 Coder 实现中)**:
  - **净值置信带 → 收敛为 Bootstrap Sharpe CI(标量),不提供逐点带。** 依据:回测引擎产**单条真实净值路径**(`equity_curve[]:{date,equity,drawdown}`);validation 只有 MC(Sharpe p 值、非路径分位)/ bootstrap(标量 Sharpe CI)/ walk_forward(分窗),**无逐点净值带数据**;从标量 CI 凑逐日带=造假、踩 DE-FAB 红线。**前端 A3**:净值图画真实 `equity_curve`+`drawdown`;置信展示用标量 `bootstrap_sharpe_ci`+WF 分窗;**契约措辞「净值置信带」→「Bootstrap Sharpe CI + 真实净值/回撤 + WF 分窗」**。
  - **真·逐点净值带**(产品后续若要)=独立 backlog **BACKTEST-EQUITY-BAND-001**:需 MC 模拟净值**路径族**→存逐日 p5/p50/p95(新统计特性 + `ts_backtest_equity_points` 加列 + 引擎改),非本 handoff 范围。
  - **列表端点 `GET /quant/backtest/runs`(建中)**:`?ts_code=&status=&limit=&offset=` → `{rows,total,limit,offset}`;每行摘要=run_id/run_at/ts_code/strategy/params/start_date/end_date/samples/trades/win_rate/total_return/annual_return/max_drawdown/sharpe/final_equity。**`ts_backtest_runs` 仅持久化成功=completed 历史;`status` v1 语义=completed,在飞/失败走 `GET /tasks`**(前端若需失败入同表=v2 task_runs merge,单议)。合并后转 CLOSED。

### BE-HANDOFF-011 Alert ActionQueue 缺少来源 ID

- 状态:**CLOSED**（2026-06-16，小改已落地；零前端改动）
- 发现日期:2026-06-16
- 关闭日期:2026-06-16
- 前端任务:`FE-P9-005`(到位触发 → ActionQueue + 转决策卡)
- 现象:
  - ALERT 触发写 `action_queue.payload` 时原来只带行情/评估 `snapshot`，前端「转决策卡」拿不到规则来源的 `source_report_id` / `trade_plan_id`，只能置灰。
- 后端处理结果:
  - `action_queue.payload` 保留原 `quote/price_basis/threshold_value/evaluation` 等证据字段不变，并在有值时追加 `source_report_id`（来自规则 `params.source_report_id`）与 `trade_plan_id`（来自规则列或 `params.trade_plan_id`）。
  - 无来源 ID 时不放这两个键，前端继续真实置灰，不造假。
  - 测试覆盖带来源触发后 `GET /action-queue` payload 含 `source_report_id/trade_plan_id`，以及无来源触发后 payload 不含这两个键。

### BE-HANDOFF-009 C7b Market 事件链缺结构化「宏观叙事 → 催化剂 → 标的」链路字段

- 状态:**CLOSED**（2026-06-16，v1 纯规则分组已上线；LLM 叙事润色留 v2，不在本次范围）
- 裁定（后端架构师 2026-06-16，已核 schema）：**主体是只读聚合 join，不是新建抽取管线**——结构化底料大部分已现成：
  - `path` 直接取 `a_share_mappings`(`topic/industry_chain_node/relation_type/relation_strength/evidence/evidence_source`，与请求 schema 1:1)；
  - `citations[]` 取 `event_source_links`(`raw_news_id→news_id/source_role/similarity_score`) join `news_articles`(`title/source/url/published_at`)；
  - `narrative`/`catalysts` 取 `events`(`event_title/event_summary/event_type/event_level/event_time/final_confidence/affected_topics`)；`targets` 取 `event_a_share_impacts`(`impact_direction`)。
  - 唯一新建：**narrative 分组**（v1 纯规则按 `affected_topics/event_type/时间窗`聚类，写 `audit_id=event_narrative_rules_v1`；LLM 只作为 v2 润色候选，不在 v1 调用），预算成小 `event_narratives` 快照表由 Dramatiq 任务产出。
  - 端点：`GET /events/chains?limit=&offset=&ts_code=&theme=&min_confidence=` 同步 `def`、`fetch_page` 分页、绑定参数、`{"detail":...}`；**不改 `/events`、`/events/impacts` 平铺契约**。
  - 落地分两步：**v1 纯规则分组 + 聚合端点**（先解锁前端，不引 LLM）→ **v2 LLM 叙事润色**。四条硬要求（结构化 path / 逐节点 citations / confidence+impact_level / 可审计 audit_id）均可满足。
- 状态(原始):OPEN
- 后端处理(2026-06-16):
  - 新增 Alembic `20260616_045_event_narratives.py` + `schema.py` 同步 `event_narratives`/`CORE_TABLES`。
  - 新增 Dramatiq task type `events.narrative_grouping`，服务 `event_narrative_service.run_event_narrative_grouping()` 纯规则聚合并 `ON CONFLICT(slug) DO UPDATE` 幂等写入。
  - 新增只读同步端点 `GET /events/chains?limit=&offset=&ts_code=&theme=&min_confidence=`，返回 `{rows,total,limit,offset,generated_at}`；`path` 来自 `a_share_mappings` 结构化字段，`citations[]` 来自 `event_source_links` join `news_articles`，不改 `/events` 与 `/events/impacts` 平铺契约。
  - 验证：`alembic upgrade head` 已从 `20260616_044` 升到 `20260616_045`；`pytest -q -m 'not integration and not slow'` 通过；`tests/test_be_handoff_009_event_chains.py -m integration` 通过。
- 发现日期:2026-06-16
- 前端任务:`FE-P9-013`(Market 事件链演进,逻辑链/催化剂视图)
- 发现位置:
  - 后端 `GET /events`(`src/api/news_event_routes.py:list_events_api`) 实际返回事件平铺列表,formatter 透出 `id/title/summary/event_type/severity/confidence_score/status/occurred_at/first_seen_at/affected_topics/affected_industries/source_tier/sources/confidence_breakdown` 等。
  - 后端 `GET /events/impacts` / `GET /events/by-stock/{ts_code}`(`list_event_impacts_api`) 实际返回影响平铺列表,底层 `list_event_impacts` select `i.*` + `event_title/event_summary/event_type/event_time` + 聚合 `sources/source_priority`;因此可拿到 `event_id/ts_code/stock_name/impact_direction/impact_level/impact_path/mapping_confidence/final_confidence/reasoning/risks/market_validation/source_tier/sources` 等。
  - 事件写入处 `event_driven_news_workflow.create_impacts_for_events` 的 `impact_path` 只是文本串,例如 `事件标题 -> topic / industry_chain_node -> stock_name` 或 `事件标题 -> direct news link -> ts_code`,不是结构化链路。
  - `event_source_links` 表有 `news_id/legacy_news_id/source_role/similarity_score/source/source_type/metadata`,但现有 `/events` 与 `/events/impacts` 只返回聚合 `sources`,不返回逐条 citation/news link。
- 现有字段能做到哪一步(前端可降级但不等于 C7b 完整验收):
  - 可以继续在现有 `EvidenceTimeline` 上展示事件/影响平铺时间线,并用 `impact_level/final_confidence/source_tier/sources` 做 provenance。
  - 可以把 `affected_topics` 或 `impact_path` 文本作为「映射路径」展示,或按 topic 粗分组,但这只是弱降级:无法证明宏观叙事与催化剂的层级、因果方向、边置信度和引用证据。
  - 可以在 `InsightDrawer` 展示 `impact_path/reasoning/risks/market_validation`,但不能把 `impact_path` 字符串拆成可信结构化节点,否则会伪造链路关系。
- 缺口:
  - 缺结构化 narrative 分组:`narrative_id/name/summary/category/time_range/confidence/source/audit_id`。
  - 缺 catalyst 节点:`catalyst_id/event_id/title/type/occurred_at/impact_level/confidence/summary` 与其归属 narrative。
  - 缺链路 edge:`from_node_id/to_node_id/relation_type(direction/causes/maps_to/benefits/risks)/confidence/evidence`。
  - 缺标的映射结构化路径:至少 `topic/industry_chain_node/relation_type/relation_strength/evidence/evidence_source`,不要只给 `impact_path` 文本。
  - 缺 citation 明细:每个 narrative/catalyst/edge/stock impact 需要 `citations[]:{news_id,title,source,url,published_at,source_role,similarity_score,audit_id?}` 或等价结构,以便前端 `CitationChip` 不造来源。
- 期望后端处理(推荐新增只读聚合端点,避免破坏现有 `/events` 平铺契约):
  - `GET /events/chains?limit=&ts_code=&theme=&min_confidence=` 返回分页 `{rows,total,limit,offset,generated_at}`。
  - 建议 `rows[]` 结构:
    ```json
    {
      "chain_id": "string",
      "narrative": {
        "id": "string",
        "name": "AI算力链供给收缩",
        "summary": "string",
        "category": "macro|policy|supply_chain|earnings|market_signal|other",
        "time_range": {"start": "2026-06-01T00:00:00Z", "end": "2026-06-16T00:00:00Z"},
        "impact_level": "HIGH",
        "confidence": 0.82,
        "citations": []
      },
      "catalysts": [
        {
          "id": "string",
          "event_id": "uuid",
          "title": "string",
          "type": "policy|supply_chain|price_move|earnings|market_signal|other",
          "occurred_at": "2026-06-16T09:30:00Z",
          "impact_level": "direct|secondary|weak|HIGH|MEDIUM|LOW",
          "confidence": 0.76,
          "summary": "string",
          "citations": [],
          "targets": [
            {
              "ts_code": "000001.SZ",
              "stock_name": "平安银行",
              "impact_direction": "positive|negative|neutral|mixed",
              "impact_level": "direct|secondary|weak",
              "confidence": 0.71,
              "path": {
                "topic": "string",
                "industry_chain_node": "string",
                "relation_type": "supplier|customer|beneficiary|risk_exposure|direct_news_link|other",
                "relation_strength": 0.7,
                "evidence": "string",
                "evidence_source": "yaml|news|announcement|market_signal|llm|other"
              },
              "citations": []
            }
          ]
        }
      ],
      "edges": [
        {
          "from": "narrative:string",
          "to": "catalyst:string",
          "relation_type": "contains|causes|amplifies|maps_to|risks",
          "confidence": 0.8,
          "evidence": "string",
          "citations": []
        }
      ]
    }
    ```
  - 如暂不新增端点,也可在现有 `/events` 和 `/events/impacts` 追加上述 `narrative/catalyst/chain_edges/citations/path` 字段,但必须保持旧字段语义不变。
- 前端处理(当前):
  - `FE-P9-013` 先不实现链路 UI,避免凭 `impact_path` 文本和 topic 猜因果链。
  - 待后端补字段或确认允许降级版后,前端再在现有 Market「事件链」内复用 `EvidenceTimeline` + `InsightDrawer` 落地,不新建重页。

### BE-HANDOFF-010 前端 smoke 最小真实种子数据请求

- 状态:**CLOSED**(过气结案·2026-07-01)——B 组 smoke 种子后端已补齐(见下「后端处理结果」)、FE-REFACTOR-001 早已收口;该 rerun 上下文作废,不再是待办。
- 发现日期:2026-06-16
- 前端任务:FE-REFACTOR 真机 smoke 总验中的 B 组复跑
- 背景:
  - 本轮前端 smoke A 组已用真实 API 创建 USER 主题/层级/成分、plan `#5` 成交回填、ActionQueue pending item 并验证 ACK/DONE/DISMISS。
  - 以下路径依赖后端数据采集或后台任务产物,前端不应手工伪造样本或直接写库;需后端补最小真实数据/跑任务后再复跑 B 组。
- 请求后端补齐的最小数据:
  - 1 支 `ts_code` 的真实龙虎榜记录,或跑一次龙虎榜采集/回填,用于验证 `GET /market/dragon-tiger?ts_code=` 返回 `items[]` 的数据渲染路径。
  - ≥1 行 Polymarket 事件概率,或跑宏观概率同步任务,用于验证 Market 温度计概率条、更新时间、source 与固定 disclaimer `非投资依据`。
  - ≥1 条外文新闻跑后处理:翻译写 `title_cn`,主题打标写 `themes[]`,用于验证 `title_cn` 渲染与 `GET /news?theme=<slug>` 主题筛选真实命中。
  - ≥1 个 `kind=SYSTEM` 主题,用于验证 `ThemeConfigModal` SYSTEM 只读态(字段/按钮禁用 + 提示),并供主题筛选 chips 使用。
- 验收口径:
  - 这些数据只用于前端 smoke 数据路径覆盖,不要求修改任何 HTTP 契约。
  - 后端补齐后,前端复跑 B 组并把真实 `id/ts_code/slug/字段` 回填当前 active smoke 记录;缺数据继续标注待 B 组,不造假。
- 后端处理结果(2026-06-16):
  - 龙虎榜:已有真实 Timescale 缓存命中 `ts_code=300620.SZ`(`光库科技`),`GET /market/dragon-tiger?ts_code=300620.SZ&days_back=30&page_size=20` 对应服务层返回 `total=2`,首条 `trade_date=2026-06-16`,`reason=连续三个交易日内，涨幅偏离值累计达到30%的证券`。
  - Polymarket:已跑宏观概率同步,`GET /macro/event-probabilities?limit=2` 对应服务层返回 `disclaimer=非投资依据`,`rows>=2`;样例 `question=Will Romelu Lukaku record the most goal contributions at the 2026 FIFA World Cup?`,`outcome=No`,`probability=0.994`,`end_date=2026-07-20`,`fetched_at=2026-06-16 20:01:20`。
  - 新闻:补 1 条真实来源英文新闻样本 `news_id=675877`,source `marketwatch`,url `https://www.marketwatch.com/story/the-chip-stock-rally-is-back-in-full-force-thanks-to-two-big-geopolitical-developments-4e3ec21d`;`title_cn=芯片股涨势全面回归，受两大地缘政治进展推动`,`title_translated_by=MANUAL_SMOKE_SEED`。
  - 主题:补 1 个 SYSTEM 主题 `theme_id=9`,`slug=system-ai-semiconductors-smoke`,`name=芯片股`,`name_en=chip-stock`,`kind=SYSTEM`。
  - 新闻主题后处理:已执行规则打标 `run_news_theme_tagging(limit=50,llm_fallback=False,translate_titles=False)`,结果 `tagged=1,llm_used=False`;`news_theme_tags(news_id=675877,theme_id=9)` 为 `tagged_by=RULE`,`confidence=0.860`,`evidence=keyword matched: chip-stock`。`GET /news?theme=system-ai-semiconductors-smoke&limit=1` 对应服务层返回该新闻且带 `title_cn` 与 `themes[].slug=system-ai-semiconductors-smoke`。
  - 说明:本次只补真实数据/跑已有任务,未修改任何 HTTP 契约;当前本地 `127.0.0.1:8000` 未启动,上述为同端点服务层验证结果。前端启动后可直接复跑 B 组。

### BE-HANDOFF-012 `/analytics/events/factor-stats` 返回 HTTP 500(SQL 别名 `e` 不可见)

- 状态:CLOSED
- 发现日期:2026-06-17
- 性质:**后端 bug**(非契约问题)。
- 发现位置:前端 `StudioEventValidation`(Studio·验证「事件来源/桶有效性」)调用 `GET /analytics/events/factor-stats?days=365`。
- 现象:返回 **HTTP 500**。前端**已正确进入错误态**(走五态 error,不伪造数据)。
- 复现:`GET /analytics/events/factor-stats?days=365`。
- 根因(已定位):后端 `src/services/event_query_service.py` 外层 SQL `ORDER BY COALESCE(e.event_time, i.created_at)` 引用了**外层不可见的别名 `e`**(`e` 只在内层子查询作用域内,外层不可见)。
- 影响:Studio 事件有效性子区无数据(已降级错误态,不阻塞 P1 前端推进;非前端范围)。
- 前端处理:不绕路、不伪造;保留错误态等后端修复。已同步记于 FE-REFACTOR-001 P1-audit(原文见 `docs/archive/plans/ARCHIVE-PLANS-FRONTEND-2026H2.md`)。
- 期望后端处理:修正外层 `ORDER BY`,改用外层可见列(或把排序键提到外层 select / 改 `COALESCE` 引用为最外层投影别名);补一个定向测试钉死 `days=365` 路径不再 500。
- 后端处理结果(2026-06-17):已修正外层排序为 `ORDER BY COALESCE(i.event_time, i.created_at) DESC`,内层 CTE 排序保持 `e.event_time` 不变;补 `tests/test_be_handoff_012_factor_stats.py` 覆盖 service SQL 与 `GET /analytics/events/factor-stats?days=365` 200 成功路径。

### BE-HANDOFF-013 FE-FIDELITY 设计稿复刻发现的后端字段/能力缺口汇总

- 状态：**CLOSED AS UMBRELLA（2026-07-20 对账）**。本条是 2026-06-30 的历史缺口汇总容器，不再作为一辆开放任务；已实现项按下列证据收口，结构性 defer/产品不做项保持原裁定，仍需实现的残项均须以 BACKEND-MASTER 或后继具名 `BE-HANDOFF-*` 单独排期，禁止把本条整体重复派发。历史分桶如下——
  - ✅ **已合**:quick-win 6 项 `02e2446`(orderbook/TCA 行级/compliance+verdict/grade/industry/daily-quotes 批量)、聚合 ②③④⑯⑱ `9a145ca`+`85c0b7f`(yoy/today_pnl/估值分位/style_tilts/概念 avg_pct)、指数日线⑳ `b2a7dac`(+count cap `1b1d3b1`)、分组 desc㉓ `2379278`。
  - ✅ **已合(2026-07-02)**:⑮ IC 关联(catalog 挂 `mean_rank_ic`/`positive_rank_ic_ratio` + `ic_as_of`/`ic_horizon_days`/`ic_available` 诚实标·滚动前瞻验证非实时·数据 8089 行)、㉒ 主题聚合(`themes` 加 `member_count`/`avg_pct_chg`·批量防 N+1·成员无行情剔均值但 count 照实)、集中度 `top1_weight`/`hhi`/`top3_weight` 下沉 `account_overview`(**个股聚合口径**·同股跨账户合并、比旧 per-position 更准)、⑲ 龙虎席位(端点+存表+按日提速·**见 FE-HANDOFF-035**;全 2021 席位回填 2026-07-02·`ts_dragon_tiger_seats` 1,003,378 行/2021-01-04→2026-07-01/1329 天 zero+partial 覆盖=0;**✅ 920/900 后缀错配 bug 已修**(码 `b532310` + 数据修复:`.SZ→.BJ` 58308 / `.SZ→.SH` 7673、与 summary 严格双边完全对齐·北交所/沪 B 席位查询已可靠);**✅ 残留 60x/68x 已诊断=真源口径**(全「融资买入榜」买方单边榜·`summary_sell=0`+东财实返 0 行·本地只存 buy=诚实镜像·**不 pad 伪 sell**)、非 bug → **⑲ 席位彻底收口**。**前端**:遇只有买方(或只卖方)席位的上榜日,展示「仅披露买方(融资买入榜)」诚实标、**不得补空席位**、见 FE-HANDOFF-035)。
  - 🅿️ **结构性 defer**(前端诚实占位):⑤ capacity（`DEFERRED / BLOCKED BY CALIBRATION AND CONTRACT`，已去重到 BACKEND-MASTER `BE-CAPACITY-ACTIVATION`）、⑪ 账户 NAV 曲线、⑫⑬ 研报 model/段级 confidence、⑩ bias confidence。
  - 🚫 **不做**:㉔ demo 登录(产品裁定)、⑧ 复盘 plan(premise 破)。
  - 前端全部诚实降级/兜底、后端补即自动渲染。
- 发现日期:2026-06-30
- 性质:**历史公开字段/能力缺口汇总**。其中 capacity 当前已有内部 PIT/TCA/容量计算能力，但公开 account rebalance 主动投影 `null`；这属于标定与契约未完成的诚实封口，不得继续描述成后端没有内部实现。
- 背景:FE-FIDELITY 逐页复刻(批1-8)对各页端点做 Codex 真库逐字段 smoke,下列项后端真无字段/能力。前端均 nullish 容错 + 诚实占位,**后端补字段即自动渲染**、无需前端再改。
- 期望后端处理:评估各项补否；capacity 仅在 `BE-CAPACITY-ACTIVATION` 的标定、样本外验证与契约裁定完成后激活，当前前端保持诚实占位。

**个股**
- 五档盘口(orderbook):无端点 → 资金 tab 右栏占位。
- 精确同比 yoy:`financial-indicators`/`financial-trends` 均无同比%(trends 只 direction/first/last)→ 前端用趋势方向替;补 yoy 可还原设计同比。

**组合**
- `today_pnl` 当日盈亏:`overview` 无 → stat 副行用集中度(top1_weight/hhi)替。
- 组合估值分位:`valuation` 无分位(个股 `valuation-percentile` 有、组合无)→ 占位。
- `capacity` 容量：`rebalance` 当前主动返回 `null`（TCA/容量参数仍是研究先验，非实现遗漏）→ 占位「口径未标定」；激活条件见 BACKEND-MASTER `BE-CAPACITY-ACTIVATION`。
- 逐标的 TCA:仅汇总 `tca[]`(无逐标的)→ 汇总卡。
- 对标独立端点:`/analytics/portfolio/benchmark` **404**;对标数据在 `backtest.benchmark` 子对象但常空 → 降级「基准数据暂无」。
- 复盘 `plan` 计划字段:`reviews` 无 → 复盘「计划」列占位。
- 持仓 `weight` 权重(P2 真数据核补,2026-07-01):`investment-accounts/positions`(`AccountPosition`)无 `weight` 字段(仅 `market_value`)→ 前端从 market_value 本地算占比%(真返 weight 则用真值);补 weight 可去前端本地计算。
- `overview.top1_weight/hhi` 集中度有持仓仍空(P2 真数据 authed 核更正,2026-07-01):真账户 1 条持仓(权重 100%)时 `overview` 的 `top1_weight/hhi` 仍为空 → **端点在但后端不计算集中度**(推翻早先「端点有 top1_weight/hhi」结论)。前端已从 positions 本地算兜底;建议后端 overview 计算 top1_weight/hhi。
- ~~`/quant/factors/bench` 对 ADMIN 仍 403~~ → **真相=前端 bug·422 字段名不匹配(2026-07-01 最终定位)**:早先截图的 403 是未 authed 态假象;authed 后真错是 **422**,`detail=[{type:missing, loc:["body","factor_ids"], input:{factor_id:...}}]`——**非 CSRF(X-CSRF-Token 已带)、非 scope、非权限**。前端 `useFactorIcSeries` 发 `{factor_id}`(单数)应为 `{factor_ids:[...]}`;且响应读顶层 `points`、真契约(本文件 §698)是 `result.factors[].ic_series`,两端都需改。bench 标「异步」→ 需真环境探 200 确认同步/异步再定修法。**此项转前端 FE 修(非后端缺口)**。

**决策**
- 决策日志 KPI `sub` 副行 / 独立 `verdict`·`compliance`:`decision-journal` 无 → 用 status/realized_pnl_ratio 表达、不显 sub。
- 偏差 `confidence`:`trade-journal` biases 无(有 score)→ 进度条用 score。
- 影子**实际账户净值曲线**:`shadow-account` 仅影子回测 `equity_curve`、无实际账户净值 → 对比只靠 `actual_vs_shadow` 指标 delta。

**研究**
- 研报**列表** model/confidence:`/reports` 列表未返(详情有)→ 列表不显。
- 研报**段级 confidence**:`sections` 无 → 段级置信 bar 不做。
- 因子 `grade`:`/analytics/stocks/{}/factors` 无(有 score/direction)→ 用 score。
- `/quant/factors` **无 IC/RankIC/IR/胜率**(仅因子目录):IC 在 `factor-conclusions.mean_rank_ic`、无独立 IC(参见 `BE-HANDOFF-005/007`)→ Zoo IC 列从 conclusions 关联。
- 风格 `style_tilts`:仅 string[] 标签、无数值 → 设计风格条形图降级为 chips;补数值可还原条形。

**市场**
- 热度榜 `industry`:无(有 concept_tags)→ 用概念标签。
- 概念层 aggregate 涨跌%:无(个股有)→ 用龙头 pct。
- 龙虎榜 `seats` 席位:~~无~~ → **✅ 已建(FE-HANDOFF-035·`GET /market/dragon-tiger/seats`)**。

**今日**
- 指数 `daily-quotes` 返空(无指数日线源)→ 指数卡无 spark。
- `daily-quotes` **批量端点**无 → 自选 spark 逐股(前端限前12行+缓存)。

**发现**
- 主题层涨跌%/`member_count`:`themes` 无 → 不显。
- 分组 `pnl`/`desc`:`watchlist-groups` 无(数量前端从 watchlist `group_id` 聚合)→ 不显盈亏。

**登录**
- 演示账户 demo 登录:auth 仅 `login`/`logout`/`me`、**无 demo 端点** → 设计「以演示账户进入」按钮前端 disabled 占位「演示账户待后端」;后端若要支持,补 demo 登录端点或公开 demo 账户。

**附:B 类(端点在·仅数据/环境空,不需后端改代码,配好/有数据即显)**:`iwencai/query`(x_claw_configured=false 未配置)、`recommendations`(当前用户空)、`watchlist-groups`(真库 0 行)、因子 IC series(`missing_cache` 待计算)、`fund-flow` 近5日(上游返 0-1 点)、`factor-direction-monitor/latest`(404 无 snapshot)。

- **架构师裁定(2026-07-01·逐项分桶,投研 agent 逐项核数据可行性)**:
  - **补 A · quick-win ✅ 已合(`02e2446`·2026-07-01·6 项+25 单测·前端可消费)**:① `GET /quote/orderbook/{ts_code}`(标 `level="L1_five_tier"`·L1 五档非 L2)、⑥ TCA 响应加 `tca[]` 行级 `{ts_code,components}`、⑨ decision-journal 加 `compliance`(=adoption_rate)+逐条 `verdict`(**四值 `win/loss/flat/pending`·前端注意 `flat`=持平**)、⑭ factors 加 `grade`(≥75A/≥50B/≥25C/else D·阈值 config)、⑰ 热榜项加 `industry`(单查防 N+1)、㉑ `GET /market/daily-quotes/batch?ts_codes=`(≤50)。
  - **补 A2 · 聚合 ✅ 已合(2026-07-01·②③⑯⑱ `9a145ca` + ④ `85c0b7f`·+16 单测)**:② `financial-trends` series 每期加 `yoy`(去年同季度·负基数→None)、③ overview 加 `today_pnl`+`today_pnl_coverage`(批量昨收·无 N+1·缺行情跳过不造 0)、④ **单开端点** `GET /analytics/portfolio/valuation-percentile?account_id=`(Σ权重×个股分位·缺数据股剔除重归一·`coverage`/`coverage_by_metric` 诚实标基于 X% 市值)、⑯ market_regime 加 `style_tilts_detail`(数值·leader/balanced→None)、⑱ 概念加 `avg_pct_chg`(**全成员均值**、非仅展示 8 只)。④ 批量查 Codex EXPLAIN PASS(命中索引、无全表扫、planning~99ms 页级可接受)。
  - **C · data-gated(Codex 核真库/接线)**:⑳ 指数日线(投研 07-01 定案:`sync_daily_quotes` 走股票 `daily` 接口拿不到指数;**取数=腾讯 K 线 `web.ifzq.gtimg.cn/appstock/app/fqkline/get`**(dev 调研 + 架构师 2026-07-01 裁·参考 simonlin/a-stock-data 源优先级[优先不封 IP]·复用现成腾讯集成 `_ts_code_to_qt`+http_client·sh/sz 前缀无歧义·历史够;**解析命门:`day` 数组 close 在第 3 位、指数无 amount/复权**;弃 Sina[限流风险]/mootdx[000001 同码歧义])·**设计=全存**(用户 2026-07-01 裁·UX 优先:全量回填指数集深史 + 盘后调度保鲜 + 读纯查表 always-warm 无冷启动;反而省掉混合版 gap-fill 逻辑、读更简单;就 8 固定指数维护轻)·**回填起点=`2021-01-01`(全市场覆盖起点·配置 `INDEX_BACKFILL_START`)**——Codex 探针证 `MIN(trade_date)=2001` 但 2001-2020 每年仅 1 票(单票早样本)、2021 起才全市场(4840→5540);**故回填起点用全市场起点非 MIN**(否则灌 20 年无全市场可比废数据)、指数深度对齐能真回测区间;终点=最新交易日·**✅ 收口(合 `b2a7dac`·Codex 回填 8 指数 15573 行 2018-04+·EXPLAIN 走 PK 索引 0.19ms·`_benchmark_curve('000300.SH')` 通;前端 benchmark/spark 可消费;899050.BJ 腾讯仅 1 行→不入集/五态)·🔧 follow-up:`fetch_index_daily` 默认 count 8000→2000(腾讯≥3000 空返 bug)**;同表 `ts_daily_quotes` 会污染 3 处 universe 查询[factor_zoo `factor_zoo_service.py:190`/factor_history `factor_history_service.py:104` COALESCE漏/fundamental_gap `fundamental_gap_backfill_service.py:151` 正则漏]→ **裁定单开表 `ts_index_daily` + 2 处 code 读者 routing**[`_daily_closes`/`list_daily_quotes`];**连带解 ⑦ benchmark 常空同根**;指数集 8 只[000001.SH/399001.SZ/399006.SZ/000688.SH/000300.SH/000905.SH/000906.SH/000852.SH]、`.env` 可配;Coder 码 + Codex 迁移 apply/回填/Sina 覆盖 bj899050 探针)、⑮ `/quant/factors` IC(依赖 IC 缓存·核 `missing_cache`)、㉒ 主题聚合(依赖 `theme_members` 有数据)、⑲ 龙虎榜席位 → **裁定 B·存表(2026-07-01 用户裁)**:源=东财 `RPT_BILLBOARD_DAILYDETAILSBUY/SELL`(席位东财独有·走 Part B 节流入口·零新基座)、存表 `ts_dragon_tiger_seats` + 盘后 sync + 游资追踪(跨股跨日追营业部)。**回填策略**:用户裁**从 2021-01-01 bulk 回填**——节流下(≥1s/调·不能提速否则封 IP)= 上榜条数 × 2 调(BUY+SELL);**Codex 先 COUNT 上榜量定耗时 + 分块跑**(可能数十小时·分批多次执行);on-demand 随查随填兜底未回填到的;going-forward 盘后 sync 保鲜。诚实:`OPERATEDEPT_CODE="0"→is_institution`(按标记不猜)、席位名原文非因果、金额标单位(元)、源挂诚实空。
  - **B · 结构性 defer(前端保持占位)**:⑤ capacity（`DEFERRED / BLOCKED BY CALIBRATION AND CONTRACT`；内部容量函数已在，公开层须等标定与契约，非“确认永缺”）、⑪ 实际账户 NAV 曲线(无快照表·需新建每日 `account_equity_snapshots`·立 backlog)、⑫ 研报列表 model/confidence + ⑬ 段级 confidence(外部源无·需我方 LLM 产)、⑩ bias confidence(**不造启发式假置信**·前端用 score)。
  - **迁移 · C 型(Codex apply)**:**㉓ 分组 desc ✅ 合(`2379278`·迁移 080·`watchlist_groups.description`)**;**⑧ 复盘 plan 关联 → 🚫 搁置(裁定 A·2026-07-01·premise 破)**——validate-before-build 拆穿:复盘是**家庭级行为偏差**(`account_trade_reviews`·`trade_journal_service._persist_trade_reviews` 写 `trade_id=0` 占位、非按笔)、`trade_reviews`(040)是**死表**(零 writer/reader)、`linked_trade_id` 无真实笔可匹配 → backfill 空转或误填 trade_id=0 造假。**真要复盘↔plan 需重设计复盘创建(产出携 plan/trade 上下文)=独立 feature、非迁移**。🅿️ gated follow-up、非马上做。
  - 🆕🅿️ **DEAD-TABLE `trade_reviews`(040) drop**(⑧ 调研副产·零 writer/reader)——并入 schemas 死类普查/DM-4 死表清理,顺手 drop。
  - **产品裁定·不做(2026-07-01 用户裁)**:㉔ demo 登录端点 —— **不开演示账户**;前端「以演示账户进入」按钮**保持 disabled 占位**(结构性不做、非待办,别再当开放项)。
  - **纠偏(vs 前端上报)**:① orderbook 非「无端点」是「service 已写、没挂路由」;⑦ benchmark 能力已在(`analytics_routes` 带 benchmark 参数)、404 是找错路径 + 基准日线空(同 ⑳ 根因)。
  - **真数据核补裁定(2026-07-01·前端 authed 实测推翻早先·已核代码)**:
    - **组合集中度 `top1_weight/hhi`(补 A·Coder ~0.1d)**:根因=**两个 overview**——基础 `account_overview`(端点 `/overview`,前端调的)**不算**集中度、`account_analysis_overview`(`/analytics/portfolio/overview`)才算(`account_workspace_service.py:501`)。修=`top1_weight/hhi/top3_weight` 计算下沉进 `account_overview`(positions 已在、cheap)、`account_analysis_overview` 复用去重;前端撤本地兜底。
    - **`/quant/factors/bench` 403 → ✅ 结案·纯前端 bug(2026-07-01)**:403 是**未 authed 态假象**;authed(ADMIN)正确 body 复测真实=**422**(`detail`:`factor_ids` Field required——前端发单数 `factor_id`、后端要 `factor_ids[]`)。外加前端把**异步 bench 当同步**(`.then` 取顶层 `points`),实际=POST 返 200 排队 task(`data.task.id`/`status:queued`)→ `GET /tasks/{id}` 轮询 → `data.result.factors[].ic_series[]{date,ic}`。CSRF(`a_stock_csrf` cookie 已带)/scope(有 bench 域)/权限**全正常、bench 端点无需动**。前端已立 **FE-FIX-002**(改异步轮询 + 字段名)。(架构师「404-vs-403 排除 `assert_account_owned`」帮缩范围到鉴权流之外→逼出真相 422。)

### BE-HANDOFF-014 盘后派生链 task `NameError` 崩溃(前端真数据审计发现·漏登补录 2026-07-01)

- 状态：**CLOSED（2026-07-20 对账）**。当前 master 已改为 registry/canonical handler 调用，台账 RT-3 的 `market.research_snapshot_pipeline` 六步真链成功且旧 `_factor_snapshot_backfill_task` NameError 未复现；K-27 `CATCHUP-CANONICAL-PIPELINES` 又以同一 canonical 六步/两步链洁净真核 PASS。本条不得再按历史失败记录重复派车。
- 发现日期:2026-07-01(FE-FIDELITY P2 真数据 authed 核·研究页任务列表)
- 性质:**后端代码 bug**(非契约、非环境)。前端仅诚实渲染 failed 态(traceback 已折叠·见 FE-FIDELITY follow-up),**不需前端改**;登此供后端修。
- 现象:真环境研究页 `/tasks` 列表两条 failed:
  - `event.postmarket_pipeline` → `NameError: name '_event_validation_backfill_task' is not defined`(`src/workers/task_handler_parts` `_postmarket_event_task`)。
  - `market.research_snapshot_pipeline` → `NameError: name '_factor_snapshot_backfill_task' is not defined`(`_postmarket_research_snapshot_pipeline_task`)。
- 影响:盘后派生链(因子快照 / 事件验证)**触发即崩** → 研究快照 / 事件研究不更新;疑为研判 `sections` 空、因子 IC `missing_cache`(见 BE-HANDOFF-013 ⑮)的真因之一。
- 与既有 investigation 的关系:台账「盘后派生调度链自 06-12 死」查的是**调度未触发**;本条是**触发后 NameError 崩**,是不同失败模式、之前未登。两者同域,合并诊断可能揭示「链死」部分真因其实是这个 NameError。
- 期望后端:修 task handler 里未定义引用(疑似重构 link-job 时函数改名/漏 import);补定向测试钉住两条 pipeline 不再 NameError。
- 关联:`docs/audits/staging-verification-台账.md`「盘后派生链」段;截图 `web-next/_audit_real_p2/lab.png`。

### BE-HANDOFF-015 · `last_distance_pct` 命名与量纲歧义(R1-10·2026-07-10 前端读码维审计)

- **状态：CLOSED（K-32 真核 PASS·2026-07-21）**。后端保留 `last_distance_pct`，additive 投影逐值 `last_distance` 与明确 unit；真实七类/unknown、null/zero、五 CRUD 同形、零回写及非 Alert 出口零误增均通过。前端可消费新字段并按 unit 渲染，不再读取名称误导的 legacy 字段。
- 现状(读后端源码 `src/services/alert_rule/evaluation.py`):写入 `last_distance_pct` 的 `distance` = **「当前值 − 阈值」的差**,量纲随 rule_type 变——`drop_pct − threshold`(百分点差)/ `percentile − threshold`(分位差)/ `severity_score − threshold`(评分差);**字段名带 `pct` 但值并非统一百分比**,也非 ratio。
- 前端现状:`DecisionAlerts`「距触发」列按 `kind="pct" pctMode="ratio"` 渲(当 ratio ×100)——对百分点差会放大 100 倍、对评分差则完全失真;**量纲属实测裁定项,前端暂不改渲染**,待本条回复后随量纲批一并修。
- **终态裁定**：价格四类=`relative_ratio`，成本跌幅=`ratio_delta`，估值分位=`percentile_delta`，重大负面=`score_delta`；新旧数值逐值相同，合法 0 保留，未知类型 unit=null。create/list/detail/update/delete 同形，旧客户端继续可读 legacy 字段。后端 PASS 后前端只消费新字段按 unit 渲染，不再读取名称误导的 legacy 字段。
- 关联:FE-QUALITY-AUDIT-001 主档 §5.1 R1 尾批(R1-10);`docs/audits/FE-QUALITY-读码维-report-20260710.md`。

### BE-HANDOFF-016 · 前端性能审查 P0/P1 后端项:Lab 只读 IC 端点(止意外写快照)+ 批量接口

- 状态:**① CLOSED(2026-07-16·后端已合 `6fb7887`·真库门全 PASS:GET 纯读零写零队·POST 默认 validation-only·幂等复用/409/DB 兜底四态验) / ② OPEN·裁降 P2(2026-07-16·⑦+1b 收口后 `/news` 热态 p50=14ms 已远低门·批量端点不再紧迫·真需要再排)**(2026-07-16·前端真环境性能审查 F-P0-1 / F-P1-1/4 派生·前端已做前端侧止血,根治需后端)
- **① ★F-P0-1 Lab 页意外写快照(最高优先)**:前端打开 Lab 页会自动 `POST /quant/factors/bench`(选中首个因子即触发)→ 后端**重算 + 写 factor snapshot**(实测 30 天 55 次、约 383 万条 snapshot、7283 条验证统计)。前端已止血(去自动触发、改用户显式点),但 `bench` 端点语义 = 重算 + 写副作用,不宜作「看 IC」的取数口。**请后端**:(a) 提供**只读 IC 端点**(GET 已有 IC / 验证结果 · 不写快照),前端页面查看走它;(b) `bench` 重算加 `factor + 时间窗 + 数据版本 + 算法版本` 幂等键(同参不重复落快照)+ 默认只验证模式、正式落快照单独确认。前端待 (a) ready 后从「显式触发 bench」切「只读展示 + 独立重算按钮」。
  - **后端交付(待合·Codex-Dev·2026-07-16)**:`GET /quant/factors/{factor_id}/validation?horizon_days=&window_days=&quantiles=&min_samples_per_date=` 直接返 `{factor,available,points:[{date,ic}],stats:{ic_mean,rank_ic_mean,top_bottom_spread,ir,win_rate,sample_size},query_version,data_latest_date,...}`，纯读且空态不补算；页面加载/切因子改走此 GET。`POST /quant/factors/bench` 仅挂「重新验证」显式动作，默认 `validation_only=true`；若 UI 未来提供 snapshot 持久化，必须二次确认并显式传 false。POST 相同 canonical 输入返既有 task；同 factor/window 的不同参数已有运行实例时 409，前端提示「该因子窗口正在验证」并勿重试风暴。完整契约见 CONTRACT-FINAL K-7。
- **② F-P1-1/4 批量接口**:首页 4 个 `/news` 串发(各 1.17~3.41s)、个股页 4 个技术信号接口分发 → 请提供**批量端点**(一次取多类新闻 / 多技术信号),减首屏请求数(首页 21→少数)。additive、旧端点保留。
- 关联:`FRONTEND-MASTER.md` `FE-PERF-AUDIT-001`(F-P0-1 / F-P1-1 / F-P1-4)。

### BE-HANDOFF-025 · 上传 multipart 端点 + readiness scan 服务端节流(上传传输性能 P1)

- 状态：**CLOSED / BACKEND FINAL GATE PASS（master `e90cf82`；最终真核 actual master `4771b6e`；2026-07-21）**。20 MiB+1 chunked 在 epilogue 前 413，exact 20 MiB/RSS、双 backend 文件所有权、取消/断连清理、30 秒 cache、慢 producer 续租、stale token fencing、Redis fail-open 与 repair 直扫全门通过。前端 multipart 消费微车现可排期。
- **① trade-journal additive multipart**：沿用同一 `POST /trade-journal/analyze`，新增单个 `file` part 与 form fields；旧 JSON 径逐字段兼容。服务端按 `CONTRACT-FINAL K-30` 分块写用户沙箱、边写计数/hash、同目录 atomic no-clobber 发布，禁止 `request.body()`、整文件 `read()` 或 Base64 副本。前端 ready 后直接提交原始 `File`，不再生成 Base64。
- **上传回归门**:Chrome 20MiB 合法文件 `FileReader.readAsDataURL=0`、请求体无 `file_content_base64`，上传期间主线程长任务 `<50ms`、JS heap 峰值增量 `<10MiB`；localhost 从用户提交到 enqueue 响应目标 `<2s`，并单独记录文件传输耗时，禁止用只返回预签名 URL 冒充任务已入队。一次用户动作只产生一次文件上传和一个后台 task；同 tick 双触发、409 接续、失败后人工重试、413/422、属主沙箱及清理均保持既有语义。
- **② readiness same-scan single-flight/短缓存**：key 含 user/account/规范化代码集/limit；30 秒只缓存完整成功结果，同 key contender 复用 owner 结果，lock release 需 token fencing，公开 JSON 不带 cache 元数据。正常 Redis 下 10 客户端同参数每 30 秒最多一次真实扫描；不同参数可并行。
- 回填:①ready 后前端切 multipart;②为服务端自治项、前端无跟改。

### BE-HANDOFF-026 · `/tasks/{id}.error_summary` 泄露 traceback 与本地绝对路径(Shadow 真核实锤·安全 P0)

- 状态：**CLOSED（R2 真核 PASS·master `e9729d1`·2026-07-18）**；R1 集中净化、最终写边界、关联编号与内部完整日志已过，R2 将公开任务列表/详情/取消的 `payload` 固定投影为 `null`，DB 与 worker 原 payload 不变。
- **现象**：Shadow 合法上传因运行时根目录不一致失败后，公开任务详情把完整 Python traceback、源码绝对路径 `/Users/shen/project/...` 与底层 `ValueError` 原样返回。根因 `src/workers/tasks.py` 将 `f"{exc}\n{traceback.format_exc()[:1500]}"` 直接写入 `task_runs.error_summary`，前端只是忠实展示后端公开字段。
- **安全边界**：`GET /tasks/{id}` 的用户可见 `error_summary` 不得含 traceback、源码/上传绝对路径、SQL/DSN/密钥或内部栈；未知异常统一安全摘要并带可关联错误码/trace id。完整堆栈用 `logger.exception` 进入内部日志；若要结构化保存内部诊断，必须与公开响应字段隔离并受 admin 权限保护，不能让前端靠截断/隐藏兜底。
- **DoD**：集中式异常→公开摘要映射/净化；已知输入错误可给安全可操作文案，未知错误给通用文案；成功任务 shape 与状态语义不变。单测至少覆盖 traceback、Unix/macOS/Windows 绝对路径、DSN/多行异常不外泄及安全业务错误仍可读。真核门：诱发一例可控失败，`/tasks/{id}` 零 `Traceback`/零绝对路径/零敏感串，服务日志凭同一错误码仍能定位完整栈。
- **独立运行时处置**：本次 Shadow 成功链阻塞先由 Codex-DB 把 interactive worker 从 `/Users/shen/project/a-stock-codex` 切回主树 `/Users/shen/project/a-stock` 后重验；若主树同根后仍失败，再另立共享上传存储代码项，不把部署错根混入本安全修复。
- **R2 契约裁定**：公开任务行保留 `payload` 字段但固定返回 `null`，普通用户/admin 同形；任务表中的真实 payload 与 worker 入参不变。任务列表、详情、取消三个共用 `TaskRunRow` 的出口必须走同一纯投影，禁止仅删 `file_path`/`filter_expr` 的脆弱黑名单。前端当前无 task payload 消费，无需前端改动。
- **收口证据**：主树 API 与六队列加载 `e9729d1` 后，合法上传失败真任务证实 worker 仍读取完整路径；owner/admin 三个公开出口均 `payload=null`，完整响应零真实路径、原日期、Traceback、DSN/SQL/凭据，非属主仍 404。三条 DB payload 在 HTTP 前后 checksum 恒等，精确清理后门自身残留 0。

### BE-HANDOFF-027 · Ops dashboard 冷态 `MAX(date) UNION ALL` 规划展开过重(性能 P1·investigation-first)

- 状态：**CLOSED（R3 最终真核 PASS·2026-07-18）**。最终实现以 READY final summary 为健康主径、monthly summary 为 final 单点故障回退、完整 physical bundle 为双重故障正确性兜底；三次健康 dashboard 约 `450ms`，final-summary 故障三次约 `582~621ms`，十表 latest/业务 JSON 0 diff、无 N+1。完整证据见 BACKEND-MASTER `BE-HANDOFF-027` R3 与真核台账；下列一期/二期文字仅留作淘汰方案沿革。
- **一期裁定**：不做统一 Top-1（dragon-tiger 会执行 288 chunks、明显退化）；不拿现有 registry 替代物理表 MAX（覆盖不全且只表达全市场 OK 完成日）；不先上预热掩盖冷算。只继续探测严格等价混合整句：五个大 hypertable 用标量非 NULL Top-1，四财报表与 dragon-tiger 保留 MAX，仍一条 UNION ALL。该整句真库稳定 `<500ms` 且 dashboard 业务 JSON 0 diff 后才立后端实现车。
- **建议目标**：保持 dashboard JSON 业务字段 0 diff、热态不劣化；该批 latest-date 查询目标 <500ms，整页冷重算回到既有 <2s 软目标。若严格等价查询仍不可降，优先评估主树 worker/API 启动后预热 SWR，并明确 stale/failure 可观测性。
- **DoD**：后端架构师裁定实现车后，Coder/Codex-Dev 写码与单测，Codex-DB 真库跑逐臂 plan、冷/热至少 5 次、JSON 对拍；若涉及 hypertable 索引/迁移，必须按迁移 apply+ANALYZE 纪律落真库。
- **三期方向**：只以 READY 状态下的 `data_coverage_summary` 精确 latest 替代 `daily_quotes/daily_basic/adj_factors` 三个最重 arm，非 READY 必须回退物理表；flow/factor 继续 Top-1，财报/龙虎榜继续 MAX。两条 SQL 总墙钟五轮均 `<500ms`、业务 JSON 0 diff、热态不劣化后，才允许正式派 Coder；前端无需改动。

### BE-HANDOFF-028 · 报告列表首条详情合包，消除 Lab/个股两级 HTTP 瀑布（性能 P1）

- **状态：后端 `3823766` 已真核 PASS/收口，前端消费微车可另派（2026-07-19·FE-PERF-AUDIT-004 派生）**。默认/false bytes 0 diff，opt-in 仅首行详情，空/stock/RETRACTED/非属主/删除竞态与报告查询数 `1/1/2` 全门通过。当前 Lab/个股仍是两级 GET，须由前端架构师另派消费微车；本后端任务不处理 `web/`。
- **请求契约**：在既有 `GET /reports` 增 additive `include_first_detail: bool=false`。默认 false 时参数、响应数组与序列化逐字段不变；true 时 `data` 仍为 `ReportRow[]`，仅第一行可附 `initial_detail: ReportDetail`（与该行 `id` 相同），空列表无详情。不得改成所有 50 行带正文，不得让旧消费者承担详情 payload。
- **服务边界**：复用 `list_user_reports` 的 user/account/status/report_type/ts_code/RETRACTED 过滤与 `generated_at DESC,id DESC` 排序；首条详情必须以服务端首行 ID 走既有 `get_user_report(user_id,id)` 所有权/tombstone 门，禁止客户端另传 ID。最多一条额外详情读取，禁止逐行 N+1；现码门固定为 `include_first_detail=false` 或 true+空列表仅 1 次列表读，true+非空恒为 1 次列表读+1 次详情读，与 limit 无关。不得把详情列 JOIN 到全部 50 行后再丢。响应模型/OpenAPI 用独立 opt-in 行形态显式声明 `initial_detail`，禁止给基础 `ReportRow` 普遍序列化 `initial_detail:null`，也禁止让继承关系把该字段递归带进 `ReportDetail`。
- **RETRACTED/竞态语义**：默认无 status 时继续排除 RETRACTED；显式 `status=RETRACTED` 时首行详情复用既有 tombstone（正文/路径为空），不得恢复污染正文。列表后详情若因并发删除/属主变化返回 None，首行省略 `initial_detail`，不得旁路所有权重查或附别人的详情。既有运行时 tombstone 已是合法 200，但 `response_models.ReportDetail` 仍误把 `content_markdown` 声明为必填 string 且漏 `retracted_at/retracted_reason`；本车涉及详情响应模型时必须按 `CONTRACT-FINAL K-12` 一并校正（也纳入 `BE-HANDOFF-031` 的独立声明修复门），禁止让 OpenAPI 继续否认合法撤回态。
- **后端测试**：默认 false 的 query 参数、整份 JSON 与序列化 bytes 0 diff，且详情 helper 零调用；true 空列表、50 行仅首行有详情、stock `ts_code+report_type+limit=1`、非属主隔离、默认排 RETRACTED/显式 RETRACTED tombstone、并发缺详情时省略字段；报告读查询数严格为 `1/1/2`（false/true-empty/true-nonempty），limit=50 仍为 2，禁止 N+1。记录 false/true payload bytes 与服务内耗时，合包不得明显劣化列表默认径。
- **排期/前端后续**：本项与 `SCHED-OWNER-B` 组成 2026-07-19 后端双车批，代码面零重叠；两车各自 review 后先完成先串行 ff，全部 ff 后合批真核。后端实现 ff 后通知前端架构师，再另开消费微车：Lab 用 `limit=50&include_first_detail=true`，个股用 `limit=1&include_first_detail=true`，zod 接 `initial_detail` 并预填 React Query `['report', id]`，用户点非首行仍单独请求且取消旧详情。禁止后端 ff 前抢跑。
- **真核门**：后端与前端消费均 ff 后，Codex-DB 在执行时最新 master 重建运行态；隔离用户冷缓存分别打开 `/lab`、`/s/:code`，两入口默认详情均仅一条 reports 业务 GET、零后续 `/reports/{id}`，全文/引用/采纳仍真渲；另核用户隔离、stock filter、Lab 非首行切换与旧请求取消。

### BE-HANDOFF-029 · 交易复盘增量分页，消除无界 JSON 与全量富卡挂载（性能 P1）

- **状态：CLOSED / BACKEND FINAL GATE PASS（真核 actual master `2ca52b7`；K-30 overall `4771b6e`；2026-07-21）**。迁移 109、默认 bytes、快照 `50/50/1`、并发插入无重漏、HMAC cursor/跨进程、查询数、索引与性能全门通过；前端 review pagination 消费微车现可排期。
- **契约裁定（additive）**：旧请求默认行为和 `data: ReviewRow[]` 逐字段不变；新增 opt-in `paginated=true&limit=50&cursor=`（`limit 1..100`），返回 `data={items,total,limit,has_more,next_cursor}`。采用带 `snapshot_max_id` 的 `review_date DESC,id DESC` keyset；不用 OFFSET，确保翻页期间并发新增不造成既有快照重漏。cursor 绑定 account 作用域，非法/mismatch 固定 400。
- **服务/SQL门**：复用 `_owned_account`、`user_id` 与 account filter；先在 reviews 表按 snapshot/keyset/稳定排序取 `limit+1`，再只 JOIN 页内 account/trade。不得 `.all()` 后切片或逐行查询。新增 user 全账户与 user+account 两种复合排序索引，迁移、`schema.py`、`ANALYZE` 同步；默认 legacy 径保留，前端切换后生产 UI 不再调用无界径。
- **后端测试/性能**：默认请求 JSON/bytes 0 diff；分页空集、首/中/末页、相同 review_date 的 id 兜底、account filter、非属主 404、limit 边界；查询数固定且页读 SQL 显式有界。至少用 500/1000 marker 行记录默认/分页 payload bytes 与服务耗时，页大小 50 时返回行与内存 O(50)。契约先写 `CONTRACT-FINAL`，实现 ff 后通知前端架构师另开消费车。
- **前端后续/真核**：前端消费只渲当前约 50 条，依据 `has_more/next_cursor` 翻页并在 account/page 变化时取消旧请求；不得靠本页长度猜终页，缓存页数必须有界。后端+前端均 ff 后，Codex-DB 用隔离账户造 101 条同日/跨日复盘，并在首尾页间并发插入，核快照三页 `50/50/1` 无重漏、SQL 命中索引、属主隔离、Network cursor 与 DOM 当前页；按精确 account/review ID 清直接种子和派生物。

### BE-HANDOFF-030 · ADMIN AUTO 主题候选列表，解锁真实收养入口（逻辑 P1）

- **状态：BACKEND CLOSED / K-31 CODEX-DB PASS（2026-07-21）**。`GET /admin/themes/auto-candidates` 已上线并经真实 ADMIN/USER、三状态分页、2/3 SQL、adopt/reject 与普通 `/themes` 零 AUTO 门通过；后端不再开放。前端若消费，单独排仅 ADMIN 候选分组微车，不得恢复普通 `/themes` 混入 AUTO 的假数据。
- **契约裁定（additive）**：新增 `GET /admin/themes/auto-candidates?status=ACTIVE&limit=50&offset=0`，响应 `data={rows: Theme[],total,limit,offset}`；只列 `kind='AUTO' AND user_id IS NULL`，默认 ACTIVE，`limit 1..100`，稳定 `id DESC`。沿用现有 Theme 行形与批量 member_count/avg_pct_chg 统计，禁止 per-theme N+1。普通 `/themes` 的参数、可见性与 JSON 逐字段不变，不给它加会按角色偷偷变形的 `include_auto`。
- **权限/动作闭环**：route 必须 `Depends(admin_user)`；普通 USER 直接请求固定 403，且不能通过 id 枚举候选。adopt 成功 AUTO→SYSTEM、reject 成功 AUTO→ARCHIVED 的既有事务语义不变；并发已被处理时保持现有 404/400 语义。列表与动作必须在同一 admin 权限边界下对拍。
- **后端测试**：ADMIN 的 ACTIVE 空/多行/分页/稳定排序、ARCHIVED 显式过滤、普通 USER 403、普通 `/themes` 前后 bytes 0 diff；候选统计一次批量、零 N+1；adopt/reject 后候选 total 与普通 `/themes` 的 SYSTEM 可见性分别正确刷新。
- **前端后续/真核**：后端 ff 后另开前端消费车，仅 ADMIN 请求并在主题区分组显示“待收养候选”，USER 零候选 GET/零按钮；成功动作分别失效候选与普通 themes。Codex-DB 用隔离 AUTO 行核 ADMIN 可见→收养→SYSTEM、USER 零可见/直接 403，按精确 theme/member ID 清理。

### BE-HANDOFF-031 · ReportDetail / TradePlanListResponse / AlertRuleListResponse 声明对齐运行时（契约声明漂移）

- **状态：CLOSED（K-32 真核 PASS·2026-07-21）**。`BE-HANDOFF-028` 已关闭 ReportDetail；剩余 `TradePlanListResponse`、`AlertRuleListResponse` 已对齐现有分页运行时并移除伪 `items`，AlertRule 新旧距离字段及 enum 已显式声明。HTTP 空/非空页与扩展字段真核无强过滤漂移。
- **实现门**：严格按 `CONTRACT-FINAL K-12/K-13/K-15` 修改 `src/api/response_models.py` 与契约测试；不得改 route/service 查询、默认过滤、分页上限或成功信封。若把 route 改为强 `response_model` 校验，必须证明 ACTIVE 与 RETRACTED 两类报告、空/非空 trade-plan/alert-rule 页都 200 且 JSON 逐字段 0 diff。
- **测试/真核**：OpenAPI schema 断言 nullable/治理字段与两类分页的 `rows,total,limit,offset` 全在，Alert page 另含 `price_basis`，旧 `items` 不再冒充真形；HTTP 对拍修前记录与修后响应 bytes（动态时间字段归一后）零业务差异。无迁移、无真库写需求；可随相关后端车合并，不阻塞前端消费已经在线的运行时契约。

### BE-HANDOFF-032 · 成本价预警必须确定绑定账户（跨账户真义）

- **状态：CLOSED（K-28 `ALERT-RULE-INVARIANTS-R1` 真核 PASS·2026-07-20）**。create/update 共用 ACTIVE 终态校验，成本规则强制同属主账户，评估按 `user_id+account_id+ts_code+ACTIVE` 精确取持仓，存量异常规则 fail-closed；R1 nullable `rule_id` 的 batch/single/并发/幂等与真实 worker 门均通过，本条不再作为开放车。
- **契约/实现门**：按 `CONTRACT-FINAL K-16` 把成本价规则的账户绑定变成确定性不变量：创建此 `rule_type` 时 `account_id` 必填并校验账户属主；PATCH additive 接受 `account_id`，仅允许绑定当前用户账户。存量未绑定成本价规则不得再退化为“任取最近持仓”并触发，可返回明确 `CONFIG_REQUIRED/account_binding_missing` 证据或保持不命中，直到用户补绑。其他 6 类规则、列表 JSON 与非成本价评估保持兼容。
- **测试/真核**：至少两账户同一 ts_code、不同 cost basis，反向更新时间后阈值/证据仍严格来自绑定账户；跨用户 account_id 创建/修改 404/403 且零泄露；存量 null 不触发；账户删除/无持仓诚实降级。Codex-DB 用隔离双账户规则核 scheduler 与 trigger/action 派生，按精确 account/rule/trigger/action ID 清理。后端 ff 后再开前端小车补账户选择、历史规则补绑与 strict schema；前端不得先用默认账户掩盖存量歧义。

### BE-HANDOFF-033 · Action Queue 状态迁移 CAS 与终态单调

- **状态：BACKEND CLOSED / K-31 CODEX-DB PASS（2026-07-21）**。ACK/resolve 已改为属主+旧状态条件 CAS；三组独立 backend 并发、幂等时间戳/checksum、精确 409、同形 404 与 lifecycle 计数均通过。后端一致性边界已关闭；前端仅剩按 action id 的共享同步锁与冲突后精确刷新 UX 微车。
- **契约/实现门**：按 `CONTRACT-FINAL K-16` 用单条条件 UPDATE/CAS 固化矩阵：ACK 仅允许 `PENDING→ACKED`，重复 ACK 可幂等返回当前 ACKED；resolve 仅允许 `PENDING|ACKED→DONE|DISMISSED`，同终态重复请求幂等，不同终态或对终态再 ACK 固定 409，并返回可识别冲突 detail。`DONE/DISMISSED` 永不可回退。属主过滤必须与状态谓词同在一条 UPDATE，禁止先读后写竞态；时间戳只在真实迁移时首次落下，幂等重放不改写。
- **测试/真核**：线程/事务并发覆盖 ACK↔DONE、ACK↔DISMISSED、DONE↔DISMISSED，最终只允许一个合法终态；跨用户仍 404/零泄露。HTTP 串行与并发 409/幂等语义对拍，Today/lifecycle group 计数不因重放反增。后端 ff 后前端另补按 action id 的共享同步 ref/promise 锁、冲突后精确刷新；按钮锁只能改善 UX，不能替代本条 CAS。

### BE-HANDOFF-034 · 市场信号来源时间 + 显式零值纠正（通知项·前端零改）

- **状态：NOTICE / NO FRONTEND ACTION（2026-07-19）**。后端按 `CONTRACT-FINAL K-19/K-20` 修复历史来源时间与 truthiness 错误，不新增端点、参数或响应字段，既有 zod/schema 无需调整，也不得占用当前前端开发。
- `/news[].published_at` 的 shape 不变；由融资融券、股东人数、分红与行业资金流合成的新闻将显示真实源数据日期，而不再随后端重跑日漂成“今天”。前端继续展示既有时间字段即可，不要自行改写为当前日；stale/unavailable 行业缓存不会再产新闻。
- `trade-plans.confidence=0` 与 alert rule `cooldown_seconds=0` 将按显式零值原样保存/返回；现有前端 schema 已允许数值 0，禁止再用 `value || default` 二次吞零。market regime 与 factor 修复为内部计算口径，不产生前端消费动作。

### BE-HANDOFF-035 · 报告双表一致性 + 事件报告范围纠正（通知项·前端零改）

- **状态：BACKEND LIVE / NO FRONTEND ACTION（2026-07-19）**。报告双表 R2 与事件窗口均已生产真核收口；后端按 `CONTRACT-FINAL K-21/K-22` 修复内部原子性与内容范围，不新增端点、参数或响应字段，不占用前端开发。
- 用户报告公开 ID 仍是 `report_documents.id`，legacy id、列表/详情、RETRACTED 200 tombstone、`include_first_detail` 与默认过滤均保持。修复只保证新建用户报告不会出现内部 report 已有但列表不可见，并让 ARCHIVED/RETRACTED 在 linked 双表一致；前端不得改用 legacy report id。
- 事件驱动报告正文将只显示本轮 event IDs，个股报告“过去 7 天事件”将真实按该报告行情 as-of 日取 7 个自然日并排除未来。字段 shape 与排序规则不变；前端继续消费既有内容，不自行补回被后端排除的全局/过期事件。

### BE-HANDOFF-024 · 收官班车后端四件(2026-07-17 真核实锤·附原始 ID)

- 状态：**CLOSED（2026-07-20 对账）**。①坏 realtime quote 已回退 stored；② coverage OOM 已由 DP-P0-2b 月桶增量化/bootstrap/READY no-op 真核关闭；③回测默认日已 clamp 到最新已收盘且已入库行情日；④ alert facade 三动词实体响应已回归。四项实现与真核证据均已进入 BACKEND-MASTER/台账，下列为历史问题原文。
- **① 存量价判定洞(⑪·用户面惊吓级)**:`account_workspace_service` quotes 字典只滤 `item.get("ts_code")`——**坏 quote(price 0/None)照进字典被标 `price_source="realtime"`**,前端拿不到 stored 信号 → UI 显 0.00/-100%。请修判定:quote 价无效(0/None/非正)= 该票走 stored 回退 latest_price 并如实标 stored(前端标识链 `a14acb5` 已就位零改)。
- **② coverage 刷新 OOM(⑤·BE-021 ② SIGKILL 族复发)**:刷新 task 4446 全量 `COUNT DISTINCT ts_daily_quotes` 把 PG 后端 OOM SIGKILL→task FAILED 无快照;事后低内存单线程重算 44.3s 恢复。**前端半已全 PASS**(空态 12.84ms hint/strategy 零拖垮/异步真触发)——就差任务本体能跑完:请按 BE-021 ②(会话级 work_mem/statement_timeout/低内存重算径固化)收口。
- **③ 回测默认日期洞(⑧·车B 回测链被阻)**:前端 body 只传 `{strategy, ts_codes}` 零日期,后端默认取**今日**(07-17)而最新行情 07-16 → tradable filter 全滤「无可交易标的」(task 4473/4475/4476 全败)。请默认日期 clamp 到**最新已收盘数据日**(PREMARKET-DATE-SEMANTICS 同口径);⑨WF 反例验证被此阻断。
- **④ alert-rules CRUD facade 丢返回值(③·违契约)**:DELETE rule 49 后端 200+DB 已 EXPIRED,但 facade 丢弃实体 → 响应 `data:null` 与 route 声明 `ApiEnvelope[AlertRule]` 不符(前端已同步宽容 DELETE·但 POST/PATCH 若同样丢实体会炸建/改流,请 facade 按声明返实体)。
- 回填:修后随下轮班车逐件复验;①③ 阻塞 FUNC-004 P1-2 与车B回测/WF 收口。

### BE-HANDOFF-023 · trade-plans summary 请补 additive 已实现盈亏总额(前端已撤反推·低优)

- **状态：CLOSED（K-32 真核 PASS·2026-07-21）**。既有 decision-journal summary SQL 已 additive 增真实 FILLED 总额；真实正负/null/zero、非 FILLED 脏值、tenant/code/date 过滤及固定三 SQL 全门通过。前端可切换为真实总额展示。
- **现状**:summary 仅 `AVG(realized_pnl) FILTER FILLED`(忽略空盈亏),前端原 `avg×filled_plans` 反推会被未核算成交放大——已撤反推、改显均值+口径 sub(`2a8517b`)。
- **契约（additive）**：`data.summary.total_realized_pnl = SUM(realized_pnl) FILTER (WHERE status='FILLED')`；null 自然跳过，无/全未核算 FILLED 为 null，合法 0 保留。必须复用同一属主/代码/日期过滤和同一 summary SQL，禁止 `均值×数量`、新增查询或改变 by_symbol/recent。ready 后前端可换回总额主显。
- 回填:`FE-FUNC-AUDIT-003` 车A段。

### BE-HANDOFF-021 · GET coverage-snapshot 空态同步跑 45s 全量审计(050 真核实锤)+ 审计扫表 PG SIGKILL

- 状态：**CLOSED（2026-07-20 对账）**。① GET 空态同步重算已由 DP-P0-1/OPS-PERF 改为只读快照/诚实 pending；②无界覆盖统计 OOM 已由 DP-P0-2b 的月桶增量化、生产 bootstrap 与 READY no-op 真核关闭；③契约交接纪律已固化且 BE-018 已收口。下列保留事故原文，不再重复派车。
- **①**:`GET /admin/data-sync/coverage-snapshot` **快照空时同步执行全量审计 ~45s**(前端 20s 超时·「刷新审计」按钮永远到不了)——OPS-PERF 把 strategy 改 peek 只读,**此端点漏改**。请同款 peek 语义:空态返空(前端渲「暂无快照·点击刷新」走异步),绝不同步重算。
- **②(随带·生产事故级)**:异步审计任务扫 `ts_factor_snapshots` 触发 **PostgreSQL 后台进程 SIGKILL**(`COUNT(*) FROM ts_factor_snapshots` OOM·PID 91660·10:08:19 自动恢复)——B-P1-6 审计 SIGKILL 已知族,请随 PERF-BATCH 审计任务会话级限制(work_mem/statement_timeout/单飞限流)收口。
- **③(流程)**:BE-018 `source_report_id` 语义翻转(=documents.id·旧 ID 进 `source_legacy_report_id`)**未走 FE-HANDOFF 通知**,前端真核撞出 404——契约变更请先落 CONTRACT-FINAL + FE-HANDOFF 再合。
- 回填:`FE-CONSUME-050` 真核行(BE-017 子门已 ✅);①修后前端 FE-050-FIX 一并复验。

### BE-HANDOFF-020 · 第二轮性能审查后端三项:断开取消 + 列表瘦身 + 压缩

- 状态:**PARTIALLY IN K-35**（2026-07-22）。③ JSON gzip 已纳入 K-35 `DP-F1`；② tasks/event-chains/news 默认摘要投影因会改公开字段集，仍属 `DP-F2 / CONTRACT+HANDOFF 前置`；①断开→DB cancel 本批未取证、未冒充收口。
- **① 客户端断开 → DB 取消**:实测前端 20s 超时 abort 后,后端同步 SQL 仍继续跑完(级联拖慢后续接口)。前端已透传 AbortSignal(SIGNAL-SWEEP 车铺全),但「浏览器不等结果」≠「后端停算」——请后端在请求断开时联动取消 DB 执行(FastAPI disconnect 检测→SQL cancel)。回归门:导航离开后 DB 执行 1s 内消失。
- **② 列表响应瘦身**:`/tasks` 155,593B(单条 result 最高 73,983B——result/payload 该出列表进详情接口)、`/events/chains` 1,341,657B、`/quant/factors` 默认 311,165B、news/search ~164KB。回归门:普通列表 <100KB、/tasks <50KB、事件链 <150KB。
- **③ API 未启用 gzip/Brotli**:>1KB JSON 响应启用压缩(Ops dashboard 157KB 明文)。
- **K-35 取证/边界**：七路 JSON 实测 gzip 后仅为原始 `5.2%~17.2%`，CPU `0.03~8.42ms`，可先做无 JSON 契约变更的 `application/json` gzip。tasks 500、event chains 20、news search 的主体仍巨大；压缩不等于列表瘦身，后续摘要字段必须先在 `CONTRACT-FINAL` 锁定并给前端单向消费车，未锁前禁止直接删字段。
- **K-35 DP-D-R3 新闻搜索通知（2026-07-22）**：真实宽词证明“全历史四臂并集后再精排”会产生 22 万候选、约 58 秒墙钟与数百 MiB temp；这不是前端可用能力。`CONTRACT-FINAL K-34` 已锁为每个候选臂最多 5000、总池最多 20000 的有界相关性搜索，过滤必须在臂上限前执行，池内排序/cursor/响应字段保持原契约。前端无需改请求或 zod，也不得把它描述为“穷尽全部历史”；这是一条跨端语义通知，不新开独立 `BE-HANDOFF` 或前端代码车。
- 回填:`FRONTEND-MASTER.md` `FE-PERF-AUDIT-002`;②落地后前端按新摘要形跟进 zod(additive 通知走 FE-HANDOFF)。

### BE-HANDOFF-019 · 推荐 avg_return 建议新增方向调整伴生指标(additive·低优)

- 状态:**IN BACKEND K-34 / SPEC LOCKED**(2026-07-21·已并入 `SIGNAL-EDGE`，不另计独立后端尾项；实现与真核待完成)
- **现状**:`recommendation_service.py:376` `avg_return=sum(returns)/len`——未按方向调整,成功 SELL 计负收益;前端已改标「原始收益(未按方向调整)」防误读(`11514ed`),**不改现有语义**。
- **锁定契约(additive)**:伴生 `direction_adjusted_return`——BUY 取实际收益原值，SELL/REDUCE 取反，WATCH/HOLD/无方向排除，合法零参与，空集合为 `null`；现有 `avg_return`、counts、win-rate 保持兼容。前端须等待 K-34 后端实现与真核 PASS 通知后再换主显、把原始值折叠，不得凭规格先行标成已交付。
- 回填:`FRONTEND-MASTER.md` `FE-FUNC-AUDIT-002` 车B段。

### FE-HANDOFF-053 · 报告就绪度扫描转纯读+pending 态(DP-P0-1·Lab 超时重试修因)

- 状态:**OPEN**(2026-07-17·后端已落·待前端接)
- **变了什么**:`GET /analytics/report-readiness/scan`(及单股 readiness)转零写(GET 不再物化 factor snapshot·30 股 25.6s/200 股 115.4s 的写放大与规划开销修除·回归门 30 股 <3s/200 股 <8s);readiness 行加顶层 `status: "ready"|"pending"`(additive·CONTRACT-FINAL 已登)。
- **前端行动**:①接 `status="pending"` 态——该股覆盖摘要未物化(缓存缺非数据缺·服务端已自动排队刷新),UI 显「就绪度计算中」并轮询重查(建议 30-60s 间隔);②**撤 Lab 的 20s 超时重试**(修后 p95 达门·重试是雪上加霜源)。
- 回填:真核过后本条翻 CLOSED。

### BE-HANDOFF-018 · trade-plans 采纳链双 ID 体系半迁移:report_documents.id 不可作 source_report_id(真核实锤)

- 状态:**CLOSED**(2026-07-17·后端方案 B 统一 report_documents.id·`38c85fe`·真库四门 PASS:纯新行采纳/legacy 139 回归/撞值不误配/继承字段对)——**前端行动**:`source_report_id` 恒传 `report_documents.id`·旧 `reports.id` 走可选 `source_legacy_report_id`(二选一·都传 422)·**撤纯新报告采纳禁用**(纯新 legacy=null 报告现可采纳)。(原 2026-07-16 OPEN·FE-F101 派生)
- **实测**:采纳建卡 `POST /trade-plans {source_report_id:305}`(=`report_documents.id`)→ 404 `report 305 not found`——`_source_report_for_user`(decision_journal_service:52)只查 `reports.id`;用 legacy `139` 全链通(FILLED·继承字段全对)。PREMARKET ⑥「两表写读错位」同族。
- **前端已自解**:SymbolVerdict 改传 `legacy_report_id`(detail 响应已透出·report_service:293);**但 `legacy_report_id` 可 null**(纯新体系报告无 legacy 行)→ 此类报告**前端只能诚实禁用采纳**。
- **请后端裁**:trade_plans 系仍挂 legacy `reports` 表——(a) `_source_report_for_user` 兼容双 ID(先 reports.id、miss 按 report_documents.legacy_report_id 映射);或 (b) 随双表统一迁移收尾。修后前端撤禁用。
- 回填:`FRONTEND-MASTER.md` `FE-FUNC-AUDIT-001` 先行②真核行。
- **后端回执(Coder·fix/be018-adoption-documents-id·2026-07-16·裁定=方案 B 统一 documents.id)**:`_source_report_for_user` 改查 `report_documents`(user 门+RETRACTED 门同形·继承 citations/confidence/audit_id/external_audit_id/account_id 直供·legacy 非空回查 reports 补 family/portfolio·纯新=None);**契约**=`source_report_id` 恒 documents.id + 新可选 `source_legacy_report_id`(二选一必填·都传 422·写入归一存 documents.id·CONTRACT-FINAL 已登);detail join 同源 documents。**前端行动**:legacy 值切 `source_legacy_report_id` 字段(或直接传 documents.id)→ 撤纯新报告采纳禁用;真核过后本条翻 CLOSED。

### BE-HANDOFF-017 · coverage-snapshot/async 终态任务永久复用:审计快照刷新失效(前端真核实锤)

- 状态:**CLOSED**(2026-07-17·后端已合 `2e8d7ba`:route 删固定永久幂等键+policy 挂 concurrency_key[queued/running 单飞·终态放行]·Codex-DB 四门 PASS:二次点击产新任务·快照 generated_at 真前移·运行中防抖在·「刷新审计」恢复)(原 2026-07-16 OPEN·FE-050 真核 FAIL 派生)
- **实测**:`POST /admin/data-sync/coverage-snapshot/async`(body `{force_refresh:true}`)→ 复用 16:37 已 **succeeded** 的旧任务 `3980`,21:54 刷新后仍「暂无审计快照」——**固定幂等键把终态任务当活跃复用,审计永远刷不出来**。
- **定性(两点)**:① 违 K-8 自身定义——同参复用限「撞**活跃**(queued/running)任务」,succeeded 终态不在此列;② B-P0-2 的「完成后同参返 succeeded 不新建」DB 兜底对 **bench(确定性计算·同参同果)合理**,对 **coverage 审计(时点快照·同参不同果)错配**——快照会过期、必须能重跑。
- **请后端(任选)**:(a) `force_refresh:true` 绕过幂等复用、强制新任务;(b) 幂等键含时间片;(c) 终态任务不参与复用(仅活跃任务 single-flight)。修后前端「刷新审计」链路零改(已接异步轮询)。
- 回填:`FRONTEND-MASTER.md` `FE-CONSUME-050` 真核行;修后随下轮班车复验。

### BE-HANDOFF-K-1 · B-2 候选池入池/列表/归档 API(契约 K-1·2026-07-05 上线)

- 状态:**已上线**(B-2·随 B-1 候选池列 stage/source_ref_id/stage_changed_at·迁移 082)。auth 跟同族;错误一律 `{"detail":...}`。
- **`GET /watchlist?stage=&source=&limit=&offset=`**(扩展):stage/source 过滤(大小写不敏感、服务端 upper)、limit(1..1000)/offset 仅裁剪;**响应仍 `ApiEnvelope[list[WatchlistRow]]`(AO-3·不包 `{items,total}`)**;`WatchlistRow` 新字段 `stage`(CANDIDATE/VERIFYING/VERIFIED/DECIDED/HOLDING/ARCHIVED)/`source_ref_id`/`stage_changed_at`。
- **`POST /watchlist/batch?account_id=`** body `{items:[{ts_code, source, source_ref_id?, note?}]}`(items ≥1、source 必填:SCREENER/EVENT/THEME/TARGETED/MANUAL…) → `{created:n, skipped:[{ts_code, reason}]}`;**幂等**:已在池(uq active 行)`already_in_pool` / 已持仓(user 级·任一账户)`already_holding` / 码非法 `invalid_ts_code` → skip 带 reason、不炸;新行 stage 由 server_default 落 `'CANDIDATE'`。
- **`PATCH /watchlist/{id}`** body `{stage?: "ARCHIVED", note?}`:归档走 `archive_watchlist_item`(单条 UPDATE 原子同置 `stage+status='ARCHIVED'`、释放偏唯一、允许同股重新入池);note 可单改;**前端仅允许 `stage='ARCHIVED'`,其余 stage 值 400**(流转服务端事件驱动·K-2);非本人行 404。
- 前端动作:候选池列表页接 stage/source 过滤 + 批量入池(筛选器/事件/主题一键入池)+ 卡片归档;`ARCHIVED` 行不再出现在默认列表(status 非 ACTIVE、`active_only=True` 滤除)。

### BE-HANDOFF-K-3 · B-3 待办分组查询(今日工作台·2026-07-05 上线)

- 状态:**已上线**(B-3·action_queue 多生产者 REPORT_DONE/EVENT_HIT/REVIEW_* + 分组端点)。auth 跟同族;错误 `{"detail":...}`。
- **`GET /action-queue?group_by=lifecycle`** → `ApiEnvelope[{groups:[{key, count, top:[ActionItem×3]}]}]`,五组固定序 **VERIFY/REPORT/EVENT/REVIEW/ALERT**;**无 `group_by` 保持现有 flat `{items,total,…}` 响应**(旧调用零破);`group_by` 非 `lifecycle` → 400。open 口径=status ∈ PENDING/ACKED。
- **`ActionItem`**(在 `ActionQueueItem` 上加法):`stock_name`(join stock_metadata)/`payload`/`due_at`/`created_at`/`actionable`。
- **⚠️ VERIFY 组=虚拟组**(来自 `watchlist stage='CANDIDATE'`、非队列):top=**伪 item**——`id=null`、`actionable:false`、`action='GO_VERIFY'`、`payload={ts_code}`;**前端对 VERIFY 组不渲 ack/resolve(无 queue id·会 404),点击直达个股页**。其余四组真 item(`actionable:true`)、ack/resolve 复用现端点。
- 生产者语义(前端展示参考):REPORT=`REPORT_DONE`(个股研判完成→`REVIEW_REPORT`·payload.report_id);EVENT=`EVENT_HIT`(事件命中持仓/候选池→`待重估`·payload.event_id·priority 高/中/低=50/100/150);REVIEW=`REVIEW_EXPIRED|REVIEW_T1|REVIEW_T3|REVIEW_T5|REVIEW_STOP`(→`待复盘`·payload.trade_plan_id/reason·同计划多触发各一条)。

---

## 后端 → 前端

> **协作节奏（2026-06-16 更新，解锁）：后端 `VIBE-FUSION-001` 主线已全部上线并通过 review** —— P0 决策卡/预警(B1/B2) + A1 数据兜底 + A2 因子 + A3 回测 + A4 交易画像 + B5 主题分组 + B4 新闻打标 + B3 Polymarket 端点均已实现、测试跑绿、合并 master;**仅 A5/A6 延后**。
> **前端本期可正式开工**:`FE-HANDOFF-002`(B1–B5)与 `FE-HANDOFF-003`(A2/A3/A4)均已转 **CLOSED**,字段「以实现为准」已对齐,前端据此直接排页面规格 / 起草代码并调用真实端点。
> **前置状态(非 VIBE-FUSION 主线)**:`BE-HANDOFF-001/002/003/004` 均已 CLOSED；前端可按各条后端处理结果调用真实端点，仍不得伪造数据。

### FE-HANDOFF-001 后端优化 P0–P3 已合并，对前端零契约影响

- 状态：CLOSED（仅通知，无需前端动作）
- 日期：2026-06-14
- 说明：后端性能/可维护性优化（P0–P3，merge `f9eafbf`）已合并 master。**未改任何对外 HTTP 路径、请求/响应字段或错误响应结构**——错误仍是 FastAPI 默认 `{"detail": ...}`，状态码不变。
- 前端动作：无。无需改任何调用代码。
- 备注：`BE-HANDOFF-002/003`（报告结构化字段、龙虎榜按股过滤）已 CLOSED，前端可调用真实端点。

### FE-HANDOFF-002 Vibe-Trading 融合新增能力 B1–B5 端点契约（已上线，供前端出页面规格）

- 状态：**CLOSED**（2026-06-16 —— B1/B2/B3/B4/B5 端点已按 `VIBE-FUSION-001` 实现、测试跑绿、合并 master；字段「以实现为准」与下文契约一致，可直接调用）
- 日期：2026-06-15 定稿 / 2026-06-16 转 CLOSED
- 来源：VIBE-FUSION-001 后端改造计划(原文见 `docs/archive/plans/ARCHIVE-PLANS-BACKEND-2026H2.md`)
- 用途：B1–B5 页面规格（PAGESPEC）的契约参考。**端点已上线,前端可正式开工、调用真实端点**；仍守五态/provenance/无 recharts/不伪造数据等通用 DoD。
- 通用约定：所有端点同步 `def`、错误 `{"detail":...}`、列表走分页（`limit/offset`）、多租户按当前用户隔离;金额 `DECIMAL(20,4)`、比率/占比 `DECIMAL(20,8)`、置信度 `0–1`。

**B1 · 决策卡 / 决策日志（🔴 P0）**
- `POST /trade-plans`：采纳某份研判 → 建决策卡。请求至少 `ts_code/direction(BUY|SELL|ADD|REDUCE)/source_report_id`；后端自动从 report 继承 `audit_id/citations/confidence`。
- `GET /trade-plans?status=&ts_code=&portfolio_id=`：列表。
- `GET /trade-plans/{id}`：详情，含来源研判链 + 对账字段。
- `PATCH /trade-plans/{id}`：改 `plan_price/position_pct/stop_loss_price/take_profit_price/valid_until/rationale`，或 `status=ABANDONED` 废弃。
- `POST /trade-plans/{id}/link-trade`（body `trade_id`）：成交回填，置 `FILLED`，回填 `filled_price/realized_pnl`。
- `GET /decision-journal`：历史决策日志 + 对账聚合（建议胜率、用户依从度，按 `ts_code`/区间分组，聚合接口不暴露明细全扫）。
- 状态机：`DRAFT→ACTIVE→QUEUED→FILLED→evaluated`，另有 `EXPIRED`（过有效期未成交）/`ABANDONED`。
- **字段口径（2026-06-16 定）**：`position_pct` 为**小数占比 0–1**（如 15% 传 `0.15`），与通用约定「比率/占比 `DECIMAL(20,8)`」一致；前端展示时按需 ×100 显示百分数。`plan_price/stop_loss_price/take_profit_price` 为价格 `DECIMAL(20,4)`。
- 前端要点：决策理由必带研判引用(`citations`)与 `audit_id`；置信度按 0–1 展示，缺失显未知不伪造。

### FE-HANDOFF-004 trade_plans.position_pct 口径钉死为 0–1 小数

- 状态：CLOSED（仅通知，后端已加请求校验）
- 日期：2026-06-16
- 说明：`POST /trade-plans` 与 `PATCH /trade-plans/{id}` 的 `position_pct` 已明确钉死为**计划仓位占比 0–1 小数**，例如 30% 传 `0.3`，100% 传 `1`；`1.5` 这类百分数/倍数口径会返回 `400 {"detail": ...}`。
- 前端动作：表单内部值与接口传参统一用 0–1 小数；展示百分比时只在 UI 层格式化为 `value * 100%`，不要把 `30` 或 `1.5` 传给后端。

### FE-HANDOFF-005 指数分时直接使用 `/quote/intraday/{ts_code}`

- 状态：CLOSED（仅通知，端点已上线且分时点含 `amount`）
- 日期：2026-06-16
- 说明：Today / Market 的指数分时图可直接调用 `GET /quote/intraday/{ts_code}`。外层 `prev_close` 即前端语义里的 `pre_close`；响应没有 `session` 参数，但同时返回 `today_points` 与 `previous_points`，前端按需要从点数组中自行截取盘前/盘中/尾盘时段。分时点字段为 `time/price/avg_price/volume/amount`。
- 前端动作：不要再用近 30 日日线冒充分时；上证/深证/创业板等主要指数直接消费该端点，缺点位时按真实空态展示。

### FE-HANDOFF-007 `MAJOR_NEGATIVE_EVENT` 已接入严重度评估

- 状态：CLOSED（仅通知，后端 `EVENT-SEVERITY-001` 已上线）
- 日期：2026-06-16
- 说明：B2 告警 `MAJOR_NEGATIVE_EVENT` 现在返回 `evaluation_status="WIRED"`，创建/修改为 `ACTIVE` 不再被后端强制降级 `PAUSED`。评估口径为逐股事件影响 `severity = 负面门 × level_weight × final_confidence`，默认 `threshold=0.6`、`lookback_days=5`，均可由后端配置或规则 `params` 覆盖。
- 前端动作：前端按既有 `evaluation_status` 渲染即可；这类规则可按 WIRED 态展示。触发证据在 `alert_triggers.snapshot.evaluation` / `action_queue.payload.evaluation`，包含 `matched_event`、`citations`、`candidates`、`calibration`，不要在前端重算严重度或伪造缺失证据。

### FE-HANDOFF-008 新闻主题回填收紧为 admin-only

- 状态：OPEN（需前端按权限隐藏/置灰入口）
- 日期：2026-06-17
- 说明：`POST /news/theme-tags/backfill/async` 是全局新闻主题重打标任务，后端已从普通登录用户收紧为 `admin_user`，与 `POST /news/postprocess/backfill/async` 权限保持一致。非 admin 调用会返回 `403 {"detail":"admin permission required"}`；请求/响应字段不变。
- 前端动作：如果 UI 暴露“新闻主题标签回填 / 重打标”入口，请仅对 admin 显示；非 admin 环境隐藏或置灰并提示需要管理员权限。不要通过前端降级绕过该任务，也不要伪造回填状态。

### FE-HANDOFF-009 个股分析部分数据失败改为降级报告

- 状态：CLOSED（仅通知，响应形状不变）
- 日期：2026-06-17
- 说明：`POST /stocks/{ts_code}/analyze` / async 任务在 `SaveAnalysisNode` 前的数据/打分节点失败时不再整链 500；后端会继续保存降级报告，并在 `trace[].ok=false`、报告结构化 `missing_sections[]`、Markdown「降级数据缺口」中标注失败节点与原因。`SaveAnalysisNode` 持久化失败仍按失败处理。
- 前端动作：继续按现有五态展示；报告详情看到 `missing_sections` 或 trace fail 时标 partial/数据缺口，不要把缺口补成完整结论。

### FE-HANDOFF-010 选股/建议/回测统一接入可交易域过滤

- 状态：OPEN（需前端确认列表空态与说明文案）
- 日期：2026-06-17
- 说明：`QUANT-CORRECTNESS-001 QC-4` 后端已接入统一 `tradable_universe` 过滤器：剔除当日停牌/无行情、ST、退市或非上市状态、上市少于 60 日次新、ADV 不达标标的；涨跌停不直接剔出历史事实，但会标记 `can_enter/can_exit=false`，供建议和回测避免生成不可成交动作。
- 影响：批量因子快照/选股池、仓位建议、推荐记录、技术/A3/影子回测会基于该口径过滤或降级。因此前端看到的选股列表/候选池可能比旧口径更少，这是正确性修复，不是接口异常。
- 前端动作：选股/建议列表为空时展示真实空态，说明“已剔除停牌/ST/退市/次新/低流动性/不可成交标的”；如果响应中带 `tradable_universe`，可展示原因标签，但不要在前端把被剔标的补回可执行建议。

### FE-HANDOFF-011 个股分析九段通过判定收紧

- 状态：OPEN（需前端按 partial/degraded 展示）
- 日期：2026-06-17
- 说明：`DE-FABRICATION-001 DF-1` 后端已收紧个股分析 LLM 九段报告验收：仅有标题、空正文、纯 `N/A`、拒答或 LLM 异常不再计为“九段通过”，会在既有 `trace[].ok=false`、`missing_sections[]`、`sections[].status/missing_reason` 中如实标缺失/降级。响应字段形状不变，只是 `ok/missing` 状态更诚实。
- 前端动作：报告详情看到 `trace` fail、`missing_sections` 非空或 section 非 `OK` 时展示 partial/degraded，不要把标题齐全但内容不足的报告标成完整通过；失败原因按后端返回文案展示，不在前端补假正文。

### FE-HANDOFF-012 账户现金/净资产接入交易现金净额

- 状态：OPEN（需前端确认现金/净资产展示口径）
- 日期：2026-06-17
- 说明：`ACCOUNT-FIX-001 AF-2` 后端已将账户交易流水派生现金净额并入账户 `cash_balance` / `total_assets`：买入按 `price*quantity + fee + tax` 扣现金，卖出按 `price*quantity - fee - tax` 加现金。人工存取款仍保留在 `account_cash_flows`，交易现金影响不写入人工流水，避免重复重算污染。
- 字段：`GET /accounts` 旧字段 `cash_balance` 数值会修正为 `manual_cash_balance + trade_cash_delta`；响应增量返回 `manual_cash_balance` 与 `trade_cash_delta` 供前端解释差异。`GET /accounts/{id}/overview` 的 `cash_balance/total_assets/current_cash` 等汇总值随之修正，形状不破。
- 前端动作：现金/净资产展示以 `cash_balance` 为准；若展示拆分，可用 `manual_cash_balance` 和 `trade_cash_delta` 解释“人工资金流水 + 交易派生现金”。不要把交易现金净额另行重复扣加。

### FE-HANDOFF-013 决策日志 realized_pnl 改为账户真实已实现盈亏口径

- 状态：OPEN（需前端确认文案）
- 日期：2026-06-17
- 说明：`ACCOUNT-FIX-001 AF-4` 后端已统一决策日志和账户 replay 的 `realized_pnl` 口径。`POST /trade-plans/{id}/link-trade` 连接 `account_trades` 时,`realized_pnl` 不再按 `(filled_price - plan_price) * quantity` 计算,而是按账户交易序列的含费税均价口径取该笔成交的已实现盈亏 delta。买入成交通常为 `0` 或无已实现收益;卖出/减仓才产生已实现盈亏。
- 影响：决策日志 `profitable_filled_plans/advice_win_rate/avg_realized_pnl/total_realized_pnl` 可能下降或变化,这是口径修正。若前端要展示“计划价 vs 成交价”的滑点,请另开滑点字段/文案,不要复用 `realized_pnl`。
- 前端动作：把 `realized_pnl` 文案解释为“账户已实现盈亏(含费税均价口径)”;买入回填后不要用绿色收益态误导。

### FE-HANDOFF-014 风险模型协方差行业块轻度欠预测限制

- 状态：OPEN（已知限制通知;优化器/归因消费前需确认风险边际）
- 日期：2026-06-18
- 来源：`FACTOR-RISK-MODEL-002` RM-002-B bias 面板与退化门禁修复。
- 说明：风险模型因子协方差退化 diagonal blocker 已闭合,历史坏矩阵已重写;最终 bias 复测中 `specific risk std=0.988`、`country std=1.027`、`style std=1.052` 均落带,但 `industry std=1.147` 仍有约 15% 轻度欠预测残留。
- 影响：当前风险模型可用于只读展示/研究诊断,但在优化器、组合归因、行业风险预算等消费场景中,行业块风险不得静默当作精确值。消费方应保留行业风险边际、显示模型限制,或等待 RM-002-C/VRA 离线验证后再接入生产风险预测。
- 后端后续：RM-002-C 已具体化为离线 VRA 评估,目标是把 industry bias `1.147` 拉回 `[0.90,1.10]`;不通过调半衰期/Newey-West/收缩/PSD 参数来贴合 bias。
- 前端动作：如前端新增风险模型/归因/优化器视图,请展示“行业协方差轻度欠预测约 15%”的模型限制或风险边际说明;不要把行业风险估计渲染为无误差精确值。

### FE-HANDOFF-015 因子有效性中性化升级为风险模型暴露回归

- 状态：OPEN（信号语义通知;字段形状增量）
- 日期：2026-06-19
- 来源：`NEUTRALIZE-001 N-2`。
- 说明：因子有效性 / 因子评判中的中性化口径已从 QC-3 轻量「行业 × 市值 5 档」分层升级为完整风险模型暴露回归中性化。新口径用同日 `t` 信号对同日 `t` 风险暴露投影,暴露矩阵为 `country + 行业 dummy + 10 风格`,权重为市值权重;本层不使用协方差。
- 影响：`mean_rank_ic/icir/t_stat/quantile returns` 等统计量的含义会变化,这是有意正确性升级,不是等价改动。后端在 `coverage.neutralization.method` 返回 `winsorize_1_99_zscore_then_cap_weighted_risk_model_exposure_regression`,并追加 `residual_exposure_check` 证明新路径残留暴露约为 0。
- N-2b/N-3-fix 预设语义：评估路径默认 `neutralize_preset="full"`(剥离 `country + 行业 + 10 风格`);生产选股/排序接入应使用 `neutralize_preset="risk"`(仍剥离 `country + 行业 + 风险型风格:size/nonlinear_size/beta/residual_volatility/liquidity/leverage/momentum`,但保留 `book_to_price/earnings_yield/growth` 等奖励型风格)。如后端传 `neutralize_factors`,则进入 custom 风格子集;`country + 行业`始终强制包含。
- 新增诊断字段：`coverage.neutralization.preset/selected_style_factors/retained_style_factors/always_included` 记录实际因子集;`residual_exposure_check.risk_selected_max_abs` 表示被剥离因子的残留暴露,`risk_retained_max_abs` 表示被保留因子的残留暴露。`risk` 预设下 retained 非 0 是预期,不要渲染为异常。
- 缺暴露处理：缺任一风险暴露、缺行业、缺市值的票会从中性化排序/IC 计算中剔除,并计入 `coverage.neutralization.skipped.missing_risk_exposure` 等 skip 项。前端/消费方不得把这些票保留原始信号、不得补默认暴露;若展示 coverage,请标 partial。
- N-3 收口：当前 grep 确认中性化消费者仅为因子评估/风险模型验证报告等评估路径,暂无独立生产选股排序路径在消费该函数;后端已保留 `risk` 预设入口,未来生产选股接入必须显式使用 `risk` 预设。旧 QC-3 分层仅保留为显式降级/诊断 fallback,不得静默冒充风险模型中性化;若某次结果走 legacy fallback,必须在 method/coverage 中明示。
- 共线提醒：`country + 全行业 dummy` 下 beta 不唯一识别;后端只承诺投影残差与 fitted signal,不把 beta 当可解释因子载荷展示/消费。
- 前端动作：因子有效性页面/选股解释若展示“中性化口径”,文案改为“风险模型暴露中性化”;看到 `missing_risk_exposure>0` 时标注覆盖不足,不要把统计量当全市场全集结果。

### FE-HANDOFF-016 组合优化器建议快照为 advisory-only

- 状态：OPEN（新增后端记录契约;前端展示前需接读端点/页面）
- 日期：2026-06-19
- 来源：`PORTFOLIO-OPTIMIZER-001 OPT-4`。
- 后端变更：组合优化器结果会落 `portfolio_advisory_snapshots` 快照表,仅保存目标组合与调仓建议记录,不执行任何真实下单、委托、转账或资金动作。每条记录固定带 `advisory_only=true`、`execution_status="NOT_EXECUTABLE"`、`execution_guard.advisory_only=true`。
- 展示字段：`target_weights[]`(目标权重/基准权重/上期权重/alpha)、`rebalance_plan[]`(当前权重/目标权重/差额/INCREASE|DECREASE|HOLD)、`risk_decomposition`(因子/特异/各因子贡献)、`active_exposure`(style/industry)、`feasibility`、`missing`、`provenance`、`settings_snapshot`。
- 前端动作：未来展示目标组合/调仓建议时,必须显著标注“仅建议、非自动执行”;不得渲染成可下单状态,不得提供一键执行/委托/转账入口。缺失或不可行时按 `feasibility.status` 和 `missing` 展示真实空态/降级,不要补伪组合。

### FE-HANDOFF-017 归因报告快照为只读记录

- 状态：**CLOSED / SUPERSEDED（后端已交付、前端已消费）**
- 日期：2026-06-19
- 终态纠偏（2026-07-20）：历史 `attribution_report_snapshots` 方案及独占 service 已在迁移 096 / deadcode-beta 退役，不能再作为 OPEN 契约。现役能力由 `GET /analytics/portfolio/attribution`、`account_attribution_service.py` 与 `src/quant/attribution/pit.py` 提供；前端 `usePortfolioAttribution`、`attributionSchema`、`PortfolioAttribution` 已接真端点并展示因子贡献、特异收益、总超额与 residual。
- 2026-07-23 纠偏：迁移 096 的旧表/service 仍保持退役，**不得复活**；但 K-35 真核证明现役同步 GET 无法稳定满足发布预算，因此新的 owned/versioned last-good snapshot + async refresh 是不同的数据模型与独立 `DEFER ATTRIBUTION` initiative，统一由 `FE-HANDOFF-029` 和 `CONTRACT-FINAL K-35` 管理，不重开本历史条目。
- 当前功能保持只读/非执行，缺数据诚实返回 `available=false`；当前 `t_stat=null` 是未产出而非伪造。逐期分解、风险归因、t-stat 等可另列未来增强，但不得用它们否定当前已有的可见字段，也不得把同步旧实现误称为已达到新 snapshot 契约。

### FE-HANDOFF-018 因子方向监测快照为只读记录

- 状态：OPEN（新增后端记录契约;前端展示前需接读端点/页面）
- 日期：2026-06-19
- 来源：`FACTOR-DIRECTION-MONITOR-001 FD-4`。
- 后端变更：因子方向滚动监测会落 `factor_direction_monitor_snapshots` 快照表,仅保存已落库 `factor_returns/factor_exposures` 的只读监测结果,不产生预测、推荐或任何执行动作。每条记录固定带 `read_only=true`、`execution_status="READ_ONLY_NOT_EXECUTABLE"`、`execution_guard.read_only=true`。
- 只读端点：`GET /analytics/risk-model/factor-direction-monitor/latest`。成功返回最新快照;若尚无快照,返回 `404 {"detail":"factor direction monitor snapshot not found"}`。该 GET 不会隐式生成/写入快照。
- 展示字段：
  - `direction_report.factors[style].windows[1y|3y|full]`：`cumulative_return`(口径为 `Σr` 算术和)、`compounded_cumulative_return`(显式复利参考)、`t_stat`、`ir`、`positive_day_ratio`、`top_n_positive_contribution_ratio`、`observation_count/start_date/end_date/status`。
  - `economic_explanation.beta/momentum`：FD-2 结论分类与说明。当前 Beta=`文献口径差异 + 本样本实证正溢价`,Momentum=`regime 驱动 + 文献口径差异`。
  - `orthogonality_verdict`：FD-3 正交性验收。`primary_metric="cap_weighted_exposure_correlation"`;`cap_weighted.suspect_pairs[]` 为默认健康度判定;`diagnostic_equal_weighted` 仅诊断,不要用等权相关判失败。
  - `display_contract` 与 `provenance`：展示口径、来源表、PIT/只读说明。
- 前端动作：展示时必须标注“实证方向、非预测”;累计收益主口径写成“Σr 算术和”;正交性写成“市值加权 exposure correlation 为准”;若窗口或因子 `status=insufficient/missing`,按缺数据/样本不足展示,不得补默认收益、不得隐藏 top-N 集中度。

### FE-HANDOFF-019 风险模型因子覆盖审计:EY/leverage/growth 2021-2023 覆盖受限

- 状态：OPEN（只读审计/展示口径通知;前端展示前需接读端点/页面）
- 日期：2026-06-19
- 来源：`FACTOR-COVERAGE-AUDIT-001 FC-3`;审计文档 `docs/audits/factor-coverage-audit-20260619.md`。
- 后端结论：`earnings_yield`、`leverage`、`growth` 三个 style 因子在 2021-2023 存在底层基本面 PIT 数据覆盖 ramp,不是 descriptor 过度要求历史。覆盖/协方差可用起点:
  - `earnings_yield`:覆盖稳定起点 `2023-08-31`,协方差可用起点 `2023-09-27`。
  - `leverage`:覆盖稳定起点 `2023-08-31`,协方差可用起点 `2023-09-27`。
  - `growth`:覆盖稳定起点 `2023-10-31`,协方差可用起点 `2023-11-27`。
- 降级语义：`2023-08-30`、`2023-10-31` 两个历史 `covariance_written=0` 日为良性晚起步降级;specific risk 照常写入,协方差不填假值。
- 前端/消费方动作：若展示 2021-2023 风险模型覆盖、优化器、归因或风险报告,请把上述三因子标注为 `partial/insufficient coverage`。缺历史/缺暴露必须按 missing/insufficient 展示,不得补默认暴露、不得把早期协方差缺口渲染为完整 forecast。

### FE-HANDOFF-020 系统健康汇总与 CRITICAL 结构化事件

- 状态：OPEN（新增 ops 展示契约;前端展示前需接页面）
- 日期：2026-06-19
- 来源：`OBSERVABILITY-MIN-001 OBS-1..3`。
- 后端变更：
  - `/admin/ops/dashboard` 顶层 additive 暴露 `system_health`，字段为 `status: OK|WARN|CRITICAL`、`reasons[]`、`signals{data_quality,worker,tasks,scheduler}`、`thresholds`、`generated_at`。
  - `system_health_snapshots` 保存快照时间线(`as_of/status/reasons/signals/created_at`)，用于追踪何时从绿/黄变红。
  - 当状态**进入** `CRITICAL` 时，后端复用既有 `notification_service` 的 `local_log` 通道写结构化事件，同时落 `notification_logs` 审计；连续 `CRITICAL` 不重复刷屏，`WARN/UNKNOWN/OK` 不发 CRITICAL 事件。未新造 IM/邮件通道。
- 口径来源：
  - `data_quality` 复用 data quality gate 的 fresh/stale/missing 与 coverage verdict。
  - `worker/tasks/scheduler` 复用 ops monitoring 的 worker heartbeat、队列深度、running task heartbeat、近期失败率与 scheduler errors。
  - `unknown` 必须如实展示为 unknown/WARN，不得渲染成 OK 或假绿。
- 前端动作：ops 页面可展示当前 `system_health.status/reasons/signals` 与快照时间线；CRITICAL 事件只表示“系统健康汇总进入红态”，不是交易/下单/资金动作。若未来需要 IM/邮件主动推送入口，另走 BE-HANDOFF，不在本轮假设。

### FE-HANDOFF-021 LLM 用量/预算与超预算诚实降级

- 状态：OPEN（新增 ops 展示契约;前端展示前需接页面）
- 日期：2026-06-19
- 来源：`LLM-COST-GUARD-001 LCG-1..3`。
- 后端变更：
  - `/admin/ops/dashboard` 顶层 additive 暴露 `llm_cost`，字段包括 `status`、`currency`、`limits{per_day,per_user_day,per_feature_day}`、`today{call_count,budget_exceeded_count,unknown_cost_count,cost_est}`、`features[]`、`recent_budget_exceeded[]`、`budget_touched`。
  - `system_health.signals.llm_cost` 会在 LLM 预算触顶或出现 `BUDGET_EXCEEDED` 时给 `WARN` + reason `llm_cost:budget_exceeded=N`;不会误升 `CRITICAL`。
  - LLM 预算超限时,后端不调用 LLM,产物返回/记录 `llm_degraded=true`、`degraded_reason`、`content=null` 或按既有报告降级分支标 `DEGRADED/insufficient`;不会生成假 LLM 文本或假结论。
- 前端动作：ops/设置页可展示今日 LLM 成本、预算、按 feature 用量与超预算次数。`BUDGET_EXCEEDED` 是诚实降级状态,不是系统异常、不是交易/下单/资金动作;缺 token/缺模型单价时显示 unknown,不得把 `cost_est=null` 渲染成 0 成本。

**B2 · 埋伏位 / 价格预警规则引擎（🔴 P0）**
- `POST /alert-rules`、`GET /alert-rules?ts_code=&status=`、`GET /alert-rules/{id}`、`PATCH /alert-rules/{id}`、`DELETE /alert-rules/{id}`。
- `rule_type`：`PRICE_REACH_BUY/PRICE_REACH_SELL/DROP_BELOW_COST_PCT/STOP_LOSS/TAKE_PROFIT/VALUATION_LOW_PCTL/MAJOR_NEGATIVE_EVENT`；阈值类用 `comparator(LTE|GTE|...)+threshold_value`，其余类参数在 `params` JSON。
- **每类能力口径(2026-06-16 更新，回应 BE-HANDOFF-006 / EVENT-SEVERITY-001)**：规则对象/`GET /alert-rules` 列表每条均带 `evaluation_status`,前端按此渲染能力,不靠读 `params.unsupported_reason` 猜：
  - `WIRED`(真正可 `ACTIVE` 评估触发)：`PRICE_REACH_BUY`、`PRICE_REACH_SELL`、`STOP_LOSS`、`TAKE_PROFIT`(价格类)、`DROP_BELOW_COST_PCT`(接 `account_positions.avg_cost`)、`VALUATION_LOW_PCTL`(接 `daily_basic` PE/PB 分位)、`MAJOR_NEGATIVE_EVENT`(接逐股事件严重度评分)。
  - `MODELED_NOT_WIRED`：当前无 B2 规则类型处于该状态；保留枚举供后续已建模未接线能力使用。
  - 前端据 `evaluation_status` 驱动 UI：`WIRED` 正常可埋伏;`MODELED_NOT_WIRED` 灰显/标注「待接入」。每接通一类后端改此字段,前端自动正确,契约不再改文档。
- **B2 v1 价格口径（A1 更新）**：当前为 mootdx 通达信 TCP 1 分钟盘中口径，规则/触发响应显式带 `price_basis="INTRADAY_1M"`；`last_eval_price`、`last_distance_pct`、`trigger_price` 均来自 `snapshot.quote.source="mootdx.tdx_tcp.1m"`。mootdx 为 TCP 直连，后端显式 socket timeout，不走 HTTP。
- 规则对象暴露 `last_distance_pct`（盘中 1 分钟价距触发%）、`last_eval_price/last_evaluated_at/status(ACTIVE|PAUSED|TRIGGERED|EXPIRED)/price_basis`。
- `GET /alert-rules/{id}/triggers`：触发历史（含 `trigger_price/distance_pct/price_basis/snapshot` 证据）。
- 待执行队列：`GET /action-queue?status=`、`POST /action-queue/{id}/ack`、`POST /action-queue/{id}/resolve`（body `status=DONE|DISMISSED`）。队列项 `source_type=ALERT|TRADE_PLAN|RECOMMENDATION`。
- 前端要点：通知通道沿用既有 `local/email/pushplus/serverchan/wecom`；触发证据 `snapshot` 带 provenance，按来源展示不造数据。

**B5 · 主题/赛道 + 自选分组（🟡 P1）**
- `/watchlist-groups` CRUD；分组 `kind=OBSERVE|HEAVY_CANDIDATE|CLOSED_TRACK|CUSTOM`，可绑 `theme_id`。
- `/themes` CRUD（`kind=SYSTEM` 只读、`USER` 可改，支持 `parent_id` 层级）；`/themes/{id}/members` GET/POST/DELETE（成分股）。
- **既有 `/watchlist` 端点追加可选 `group_id` 参数**（不传 = 默认分组，旧行为不变）。
- 前端要点："双赛道总览"由 `themes`+`theme_members` 配置驱动，不再写死。

**B4 · 新闻主题打标 / 赛道泳道（🟢 P2）**
- **`GET /news` 追加可选 `theme=<slug>` 参数**（不传则行为不变，旧契约不破坏）；响应**追加** `title_cn`（外文新闻中文标题，可空）与 `themes[]` 字段，旧字段语义不动。
- 打标由后台任务产出（规则优先、LLM 兜底），可审计。
- 前端要点：仅消费新增字段；`title_cn` 缺失时回退原 `title`。

**B3 · Polymarket 事件概率（🟢 P2）**
- `GET /macro/event-probabilities?category=`：只读温度计，返回 `question/outcome/probability(0–1)/end_date/fetched_at`，响应含固定 `disclaimer:"非投资依据"`。
- 前端要点：仅作情绪温度计展示，**必须显式标注"非投资依据"**，不参与任何交易/决策逻辑。

> 跨端：B1–B5 落地顺序见计划 §5（B1→B2→A1/A4→B5→A2/A3→B4/B3）。前端若发现契约缺口或需补字段，在本文以 `BE-HANDOFF-*` 回提，后端回填。

### FE-HANDOFF-003 量化能力 A2/A3/A4 前端面向契约（实现契约，回应 BE-HANDOFF-005）

- 状态：**CLOSED**（A2/A3/A4 后端端点已实现；A3 `BW-1` 已把输出字段对齐本条契约；A4 上传分析已上线）
- 日期：2026-06-15
- 回应：**`BE-HANDOFF-005`**（前端 `FE-P9-007/008/009`，Studio 因子/回测、Portfolio 复盘偏差画像）
- 来源：VIBE-FUSION-001 §3.1(原文见 `docs/archive/plans/ARCHIVE-PLANS-BACKEND-2026H2.md`)
- 关系：A2/A3 给既有管线**扩容**——因子页主入口仍是已上线的 `GET /analytics/stocks/{ts_code}/factor-history-summary`（`FACTOR-RESEARCH-001`）；本条新增"目录 + 触发计算 + 回测结果"。前端 `FACTOR-UI-001` 约束沿用（走聚合/缓存,不前端全量扫描）。
- 通用约定：错误 `{"detail":...}`；列表分页 `limit/offset`；结果带 provenance（来源/新鲜度/样本数），前端按"五态 + 来源/新鲜度"展示,统计量缺失显未知不伪造。A2/A3 路由为同步 `def` 提交任务；A4 上传入口为 `async def` 读取上传体，但重计算仍异步入队走 `/tasks/{id}`。

**异步任务模式（回应 BE-HANDOFF-005 第 2 点 —— 确认与既有一致）**
- A2 `bench` / A3 `backtest` / A4 `analyze` 均为**异步**：提交端点入队后返回 `task_id`。
- **复用既有任务基础设施**：轮询 `GET /tasks/{task_id}`、取消 `POST /tasks/{task_id}/cancel`（`src/api/operations_routes.py:453/463`，返回 `success_response(data=task)` 信封，含 `status/progress/result/error`）。**前端可直接复用 `AgentRunTimeline`，无需新轮询模式**。
- 产物 ID 在任务 `result` 内回传：A2 → 写入 `ts_factor_snapshots` 的批次标识；A3 → `run_id`；A4 → `analysis_id` + `trade_review_ids[]`。

**A2 · Alpha Zoo 因子（前端面向字段）**
- `GET /quant/factors`（因子目录，同步）。每项：`id`、`nickname`、`zoo(alpha101|gtja191|qlib158|academic)`、`theme[]`、`universe[]`、`frequency[]`、`decay_horizon`、`min_warmup_bars`、`guard_status`（防未来函数门：`pass|fail`，**前端展示"护栏已校验"徽标**）、`license`（署名：qlib158→Apache-2.0 / alpha101→Kakushadze / gtja191→GTJA / academic→价格代理披露）。
- `POST /quant/factors/bench`（异步）：请求 `factor_ids[]/universe/window/date_range`。`result` 含每因子有效性：`ic_mean/rank_ic_mean/ir/top_bottom_spread/win_rate/sample_size/window`，及 **IC 时序** `ic_series[]:{date, ic}`（供 `SuperChart` 画 IC 曲线）。
- 既有 `GET /analytics/stocks/{ts_code}/factor-history-summary`（已上线，不变）：当前值/全市场分位/自身历史分位/近 1·3 年样本 + IC/RankIC/Top-Bottom/胜率/样本数/统计窗口。
- 前端要点：IC/IR 一律 `SuperChart`，不引 recharts；有效性必带 `sample_size+window`。

**A3 · 回测（前端面向字段）**
- `POST /quant/backtest/runs`（异步）：请求 `ts_codes[]/start_date/end_date/strategy` + `params{fast,slow}` + 验证参数 `validation{monte_carlo/bootstrap/walk_forward}`。
- `GET /quant/backtest/runs/{id}`（同步读结果）：
  - 基础指标：`final_value/total_return/sharpe/calmar/sortino/max_drawdown/trade_count`。
  - 统计验证：`monte_carlo:{p_value, n_sim}`、`bootstrap_sharpe_ci:{lo, hi, confidence}`、`walk_forward:{windows[]:{idx, start, end, sharpe, return}, consistency}`。
  - 净值曲线：`equity_curve[]:{date, equity, drawdown?}`（`SuperChart`）；`run_card`：`{source, strategy, params, ts_codes, start_date, end_date, seed, data_adapter, validation_source, lookahead_policy, market_scope, provenance}`（provenance，可挂研报）。
- `GET /quant/backtest/runs?ts_code=&status=`：历史列表。
- 前端要点：结论展示**置信区间 + 前进验证一致性**,不只单点 sharpe；置信带用 `SuperChart`。

**A4 · 交易画像 / 行为偏差（前端面向字段）**
- `POST /trade-journal/analyze`（异步，上传券商导出：同花顺/东财/富途/通用 CSV/XLSX/XLS，CSV 支持 GBK 自动降级；复用 `import_batches`/`raw_import_records`）。运行时同时支持旧 JSON `file_content_base64|file_path` 与 additive `multipart/form-data` 单 `file` part；multipart 为前端零 Base64 推荐径。`file_path` 仅允许指向当前用户沙箱 `data/import_uploads/trade_journal/{user_id}/` 内的已上传文件，越界返回 `400`。
- `result` 结构：
  - `profile`：`total_trades/total_roundtrips/avg_holding_days/trade_frequency_per_week/win_rate/profit_loss_ratio/total_pnl/max_drawdown/top_symbols[]/market_distribution`。
  - `biases[]`：4 类（`disposition_effect/overtrading/chasing_momentum/anchoring`），每项 `{type, severity(low|medium|high), score, evidence(数值证据文本), metrics{}, sources[]:{row_number}}`。
  - `provenance`：`query_version/source/parser_source/rules_source/file_name/encoding_policy/format_detected/statistics_basis/sample_range/source_rows/llm_used=false`。
- 前端要点：偏差**纯规则计算、必带 `evidence` 数值证据**,按来源展示不伪造；可落 `trade_reviews`。

> 本条已按后端实现转 CLOSED，并将 `BE-HANDOFF-005` 一并关闭。前端发现缺口以 `BE-HANDOFF-*` 回提。

---

### FE-HANDOFF-006 新增 A5 影子账户能力（新端点，非破坏性，可选前端视图）

- 状态：**PLANNED**（后端 A5 v1 已实现并 review PASS，待 commit 合并；前端为可选新功能、不阻塞）
- 日期：2026-06-16
- 性质：**全新 additive 端点，零现有契约影响**——不改任何现有接口/字段，前端「不动」也无碍。
- 能力：把用户真实流水「反推」成可解释的隐含策略，用 A3 回测引擎跑「系统化执行你自己的隐含规则会怎样」，与实际已实现收益对比（A4 偏差画像的「反事实镜子」）。纯规则、无 LLM、无造假；每条推断规则带证据+置信度。
- 端点：
  - `POST /shadow-account/analyze`（异步走 `/tasks/{id}`，上传流水复用 A4 沙箱或 body `import_batch_id`）→ `result.shadow_account_id`。
  - `GET /shadow-account/{id}` → `{inferred_strategy{rules[]{type,params,confidence,evidence,sources[]}}, shadow_backtest_run_id, actual_vs_shadow{total_return/sharpe/win_rate:{actual,shadow,delta}}, audit_id, generated_at}`。
- 建议前端落点（可选）：A4 交易画像/复盘页（`FE-P9-009`）旁加一块「影子账户：隐含策略 vs 实际」。复用既有 `AgentRunTimeline` 轮询、`SuperChart` 画净值、置信度 0–1 展示、缺失显未知不伪造、推断规则挂 `evidence/sources` 走 `CitationChip` 同款来源呈现。
- 前端动作：**可选、P2、自行排期**；要做时按上述契约，端点上线后本条转 CLOSED。

---

### BE-HANDOFF-013 北向资金分钟数据疑似停更,请确认上游披露状态

> ⚠️ **编号撞号**:本条(2026-06-17·已 CLOSED)与上方「BE-HANDOFF-013 FE-FIDELITY 缺口汇总」(2026-06-30)同号。保留原号免破引用;引用时以「BE-HANDOFF-013 北向」区分,新条目请从 **BE-HANDOFF-014** 起编。

- 状态：**CLOSED**
- 日期：2026-06-17；裁定：2026-06-18
- 后端取证：东财 push2his `kamt.kline` 的 `s2n` 仍返回并把日期滚到 `2026-06-18`,但 `2026-04-09..2026-06-18` 每日值僵死为 `525188835.75,0.00,10400000.00`,属于假更新/不可用口径,不是官方实时净买入。
- 对照：Tushare `moneyflow_hsgt`/`hsgt_top10` 最新可得至 `2026-06-17`;`hsgt_top10.amount` 等成交额仍可作为官方披露口径参考,但不等价实时净买入。
- 后端处置：已删除 `GET /market/north-minute`、`src/services/north_minute_service.py` 与 `data_source_health` 的 `north_minute` 健康项；不再暴露该假更新数据。
- 前端处置：北向卡保持下线；未来若重建,需改用官方仍披露口径并显式标注非净买入/非实时限制。

---

### FE-HANDOFF-007 数据质量门禁降级标注（DQ-2，additive）

- 状态：**OPEN**
- 日期：2026-06-18
- 后端变更：`report.input_snapshot`、`data.coverage_snapshot` 与报告生成链路在消费前调用数据质量门禁；若所需数据集 `stale/missing`，产物会追加 `data_quality` 段并标 `grade="DEGRADED"`（快照另有 `status="stale|missing|fresh"`）。旧字段保留，响应形状只增量。
- 前端动作：报告/快照卡片看到 `grade=DEGRADED` 或 `data_quality.status != "fresh"` 时展示降级/陈旧数据提示；原因读 `data_quality.reasons[]`，不要前端自行补数据或把降级报告标成完整通过。

---

### FE-HANDOFF-008 风险模型因子协方差已启用 industry-only VRA 校准

- 状态：**OPEN**
- 日期：2026-06-19
- 后端变更：RM-002-C/VRA 已接生产。`factor_covariance` 落库前会应用后置 industry-only volatility regime adjustment：`RISK_MODEL_VRA_MODE=block`、`RISK_MODEL_VRA_BLOCKS=("industry",)`。基础 CNE5 协方差估计公式未改；`mode=off` 可让未来写入回到 base 口径。
- 历史处理：`factor_covariance` 历史窗口 `2021-01-04..2026-06-16` 已按 industry-only VRA 重写；country/style 项与 base 一致，industry 项校准后 bias 落带；`specific_risk` 未动。
- 前端/消费方动作：后续优化器、归因、风险预算若消费因子协方差，应把当前生产 `factor_covariance` 视为已校准 forecast；若需要展示/解释原始 base 口径，需后端另提供显式 base/shadow 对照，不要前端自行反推。

---

### FE-HANDOFF-022 2021-2022 财报回填与基本面能力口径

- 状态：**OPEN**
- 日期：2026-06-20
- 后端变更：`DATA-FUNDAMENTAL-BACKFILL-001` 已完成 2021-2022(+2023Q1)四张财报表回填与下游重算。四表为当前数据源可得的**最终/重述 vintage**；因源端不给多版本历史,版本级 PIT 物理不可行,对重大修正报告存在轻度前视限制,后端已显式记录该限制。
- 风险模型影响：RM 暴露、因子收益、协方差、特异风险、industry-only VRA 与冻结 `specific_returns` 已重算。`leverage/growth/earnings_yield` 覆盖由约 `0.17%` 提升到近端约 `99.9%`;`factor_covariance` 覆盖 `1222/1319`,剩余 97 日为早期 `obs<20` 诚实 insufficient。
- FUND-SCORE 口径：Piotroski 已恢复高覆盖可用组件(`98.70%-99.98%`);Altman/Beneish 仍返回 `insufficient_data`,原因是当前 schema 缺其完整公式所需列。前端不得把 Altman/Beneish 缺失显示为 0 分或可用。
- 报告质量门：`stock_analysis` 的 `data_quality` 已纳入 `financial_indicators/income_statements/balance_sheets/cashflow_statements` 四表检查;财报缺失或过期会使报告 `grade=DEGRADED` 并在 `data_quality.reasons[]` 给出原因。
- 旧数据边界：已生成的旧 `stock_analysis/report` artifacts 未被静默改写;前端展示旧报告时按其原始 `data_quality/provenance` 呈现,不要假定历史报告已自动升级。
- 前端动作：基本面/风险模型/报告页面可展示“2021-2022 财报已补齐但为最终/重述 vintage”的来源限制；看到 `DEGRADED`/`insufficient_data` 时展示诚实降级,不要补假结论。

---

### FE-HANDOFF-023 综合分预测力透明展示字段（FS-3，additive）

- 状态：**OPEN**
- 日期：2026-06-22
- 后端变更：`GET /analytics/stocks/{ts_code}/factors` 在原有综合分响应上新增只读字段 `factor_predictive_evidence`，并在每个经济维度 `factors[]` 项上追加 `predictive_evidence`。旧字段、旧分数、旧权重语义不变。
- 新字段口径：
  - 顶层 `factor_predictive_evidence.evidence_status="validated_economic_prior"`，含 `source.audit_path`、`source.generated_at`、`research_watchlist`（当前空）、`liquidity_emerging_signal`。
  - `factor_predictive_evidence.dimensions[<factor>]` 暴露 `oos_rank_ic`、`icir`、`coverage`、`light_gate:{pass,status,reason}`、`metric_confidence` 与 `source`。这些值来自 `docs/audits/factor-science-001-increment-1a-dedup-admission-20260622100218.json`，后端热路径不读审计文件、不重跑评估。
  - `liquidity` 的 light gate 为 pass，但 `claim="diagnostic_emerging_signal_not_production_validated"`；其余多数维度为 `claim="insufficient_evidence_economic_prior"`。
- 前端动作：展示时必须使用诚实语气：这是“经济先验经研究后保留 / 当前预测力证据不足”的透明标注，不得展示成“已验证预测力”。所有数字应同时显示来源与置信度；`liquidity` 只能标为诊断级萌芽信号，不得暗示生产权重已 tilt。

---

### FE-HANDOFF-024 TCA 成本/容量估算字段（TCA-3，additive）

- 状态：**PARTIAL：TCA 已交付；capacity 子项 DEFERRED / BLOCKED BY CALIBRATION AND CONTRACT**
- 日期：2026-06-23
- 后端终态纠偏（2026-07-20）：内部 `capacity.py` / `pit.py` / `portfolio_advisory_tca.py` 已能计算 PIT 流动性、ADV、冲击成本和组合容量；现役 account rebalance 已公开 TCA 成本行，但主动返回 `capacity=null`。这是参数仍属研究先验、公开契约未裁定下的诚实边界，不是实现遗漏。
- 字段口径：
  - `tca_estimate`：逐标的交易成本估算，分量包括 `explicit_fee/spread/market_impact`；价差为 `high_low_proxy` 低置信估算，冲击系数为 `research_prior`，不是成交承诺。
  - `capacity`：内部 snapshot 已有组合/逐标的容量、瓶颈、覆盖与 `insufficient` 证据；是否把 `capacity_min` 或指定分位映射为 `capacity_mv`、`days_to_build` 如何定义，尚未裁定。
  - `freshness`：展示行情新鲜度，数据来自 `ts_daily_quotes.amount`、qfq 收益与可交易域状态，均为 `<= as_of` PIT 口径。
- 回测：新增 `execution.cost_breakdown`，保留旧 `execution.transaction_cost`。`TCA_BACKTEST_COST_MODE=legacy_flat` 仍为默认；legacy 默认路径仅折入日期感知印花税修正(2023-08-28 前卖方 `10bps`、当日及之后 `5bps`),不引入估算价差/冲击分量。`componentized` 模式仅用于后端对比/审阅。
- 前端动作：若展示 TCA，必须标注“估算 / 非执行 / 低置信研究先验”；遇到 `status=insufficient|partial` 或缺分量时展示数据不足，不要补假成本或容量。前端 schema 已预留的 `capacity_mv/days_to_build/note` 仅是展示位，**不是最终公开契约**；在 BACKEND-MASTER `BE-CAPACITY-ACTIVATION` 完成标定且 `CONTRACT-FINAL` 先行裁定前，不得据此要求后端出值或把占位标成已上线。

---

### FE-HANDOFF-025 Beneish M-Score TTM 口径与低置信展示

- 状态：**OPEN**
- 日期：2026-06-23
- 后端变更：`FUND_SCORE_PERIOD_BASIS` 默认已从 `same_type_yoy` 切到 `ttm`。Beneish M 与 Piotroski F 的流量项按 TTM 重建,余额项仍取期末点;响应会在可用时带 `period_basis="ttm"` 与 `ttm_flows`。旧 `same_type_yoy` 可通过 env 回退做审计对照。
- Beneish 验证结论：`docs/audits/beneish-ashare-validation-20260623140953.md` 显示 `M>-2.22` 对当前可用 A 股欺诈代理无正向 lift;经济轴方向为负但不显著。因此 `M` 只能作为**连续、低置信会计风险诊断**。
- 字段语义：
  - `scores.beneish_m_score.m` 是连续 M 值。
  - `scores.beneish_m_score.flag` 仅保留为兼容/参考字段;新增 `flag_basis="beneish_1999_us_reference_line"`、`flag_validated_for_a_share=false`、`flag_confidence="low"`、`flag_interpretation="reference_line_not_manipulation_label"` 与 `threshold_references[]`。
  - `risk_signals` 中 Beneish 项改为 `key="beneish_accounting_risk"`、`signal_type="continuous_accounting_risk_diagnostic"`、`severity="LOW"`、`confidence="low"`、`active=null`;不再使用 `beneish_manipulation/HIGH`。
- 前端动作：展示连续 M 值与参考线时必须标注“Beneish 1999 US reference / A 股未验证 / 低置信”;不得渲染成“操纵”“舞弊已检测”“高严重度”或任何确定性指控。若展示 `threshold_references`,它们只能是参考线,不是 yes/no 结论。

### FE-HANDOFF-026 契约冻结:DM-3 `response_model` + 端点删并(前端契约输入)

- 日期：2026-06-23。回应后端"解锁 DM-3 + 端点删并"。
- **稳定性确认（可冻结）**：FE-REFACTOR P0–P5 + P4 业务补齐均已收口,前端消费的 API 面已稳定。后续视觉改造 `FE-VISUAL-001` 为**纯视觉(token/间距/布局),零端点改动**;唯一 imminent 变化是 `FE-MARKET-001` 下线北向卡(见③北向)。除此之外不再迁端点,**契约可冻结**。

**① 消费端点清单（keep,挂 `response_model`）**
- 权威真相源:`web/src/api/types/*.ts`(TS interface)+ `web/src/api/schemas/`(zod)+ 各 `web/src/api/*Hooks.ts` 的 `api.{get,post,put,patch,del}` 调用。共约 **130 个唯一 `METHOD path`**,覆盖域:`/auth /admin /analytics /research /capital /market /quote /hot /stocks /technical /fundamentals /news /macro /events /investment-accounts /research-portfolios /reports /quant /recommendations /workflows /tasks /scheduler /notifications /llm /config /backup /themes /watchlist(-groups) /instruments /alert-rules /action-queue /trade-plans /decision-journal /trade-journal /iwencai /meta /health`。
- **keep = 上述全量消费端点 − ③删候选**。**完整 130 行 `METHOD path → Type` 全表 + 16 zod 端点字段级 shape(可空/枚举/嵌套)已落快照:`docs/backend/FE-HANDOFF-026-contract-snapshot.md`** —— 后端 `response_model` 逐字段对齐源,不必 reverse-engineer `web/`。

**② 响应 shape（`response_model` 对齐基准）**
- **16 处前端有 zod 二次校验(契约以前端 zod 为准,双端校验)**:`GET /reports`、`/reports/premarket/latest`、`/reports/{id}`(`schemas/reports.ts`+`citation.ts`);`GET /quant/factors`、`GET /quant/backtest/runs/{id}`(`schemas/quant.ts`);`GET /analytics/portfolio/valuation`(`portfolioValuationModel.ts`);`GET /analytics/research/factor-conclusions`、`/event-conclusions`、`GET /recommendations`、`/recommendations/stats`、`POST /recommendations/evaluate`(`researchConclusionModel.ts`);`GET /analytics/report-readiness/scan`、`POST /analytics/report-readiness/repair`(`reportReadinessModel.ts`);`POST /notifications/send-report`(`reportNotificationModel.ts`);`GET /stocks/{ts_code}/financial-indicators`(`financialIndicatorModel.ts`)。后端 `response_model` 必须与这些 zod 字段**逐一对齐**,否则前端 `safeParse` 失败降级。
- **其余 ~110 端点仅 TS interface(前端运行时不二次校验)**:对齐 `api/types/*.ts`;契约保真**全靠后端 `response_model`**。
- **需对齐的两个坑**:`GET /investment-accounts/cash-flows` 在两个 hook 用了**不同 TS 类型**(`AccountCashFlow[]` vs `CashFlowRow[]`)打同一端点——后端定一个 `response_model` 时确认这俩前端类型对同一 schema 兼容,不兼容请回提。`unwrapList` 不带 schema 的 `/alert-rules`、`/action-queue`、`/trade-plans`、`/alert-rules/{id}/triggers` 只解 envelope 不校验 item 形状。

**③ 删并候选（前端已迁离/不再用 → 后端可删,删前以本条为准）**
- **端点也死(无任何 live 调用方,可连端点删)**:`GET /market/coverage`、`GET /admin/timescale/market-signals/coverage`、`POST /admin/timescale/market-signals/backfill`、`GET /market/health-check`、`POST /market/repair`、`POST /market/stock-basic/sync`、`POST /fundamentals/{income,balance,cashflow}/sync`、`GET /analytics/factors/catalog`、`GET /analytics/factors/validate`、`POST /analytics/stocks/{ts_code}/factors/backfill-missing`、`GET /analytics/stocks/{ts_code}/research-conclusions`、`/report-inputs`、`GET /analytics/trade-reviews/stats`、`POST /admin/mappings/reload`、`POST /workflows/stock-research`、~~`GET /quote/orderbook/{ts_code}`~~（**⚠️ 已复活·BE-HANDOFF-013 ① 挂路由给前端用·移出删候选·勿删**）、`GET /quote/fund-flow/holdings/batch`、`PUT /research-portfolios/{id}/positions/bulk`、账户导入流水线全套(`GET /investment-accounts/imports`、`/imports/{batch_id}/rows`、`POST /investment-accounts/{account_id}/imports`、`/imports/{batch_id}/revert`、`/imports/{batch_id}/confirm`)。**纠偏**：`GET /analytics/portfolio/attribution` 已由 `FE-HANDOFF-029` 复活并被前端真实消费，明确移出删候选。
- **⚠️ 按 method/变体粒度删,整路径不能删(部分死部分活)**:`POST /tasks` 死但 `GET /tasks` 活;`/reports/premarket/generate` 同步版死、`/generate/async` 活;`/workflows/event-driven-report` 同步版死、`/async` 活;`GET /events` 死但 `/events/by-stock`、`/events/impacts`、`/events/chains` 活;`/investment-accounts/cash-flows`(GET 与 `{account_id}/cash-flows` POST)各有死 hook 但**另有 live hook 命中同端点,保留**。
- **北向 `/market/north-minute`(已删,历史)**:后端已于 `95df686`(2026-06-18)退役(东财源取证为假更新:同值滚日期),路由/服务/健康项全删——**不在后端待删清单**。前端北向卡现调**死端点(404)**,`FE-MARKET-001` 为**纯前端撤卡**,无需后端动作、无需通道 confirm。该序列不得再当真实北向净买入;真要北向能力只能走官方仍披露口径 + 标来源限制。
- **前端死 hook 清理确认**:`fddcc9d` 已删除上述 A/B 组死 hook;A 组端点后端 Phase 2/3 可安全删;`/investment-accounts/cash-flows` 存活契约类型确认为 `AccountCashFlow[]`(② 双类型坑已消)。`0c34b8e` 已将 FE `AccountCashFlow` 补全为后端 `CashFlowRow` 14 字段完全镜像(`as T`,后端挂 responses=Bucket B);双类型坑彻底收口。
- **重复定义提醒(非删,派 `response_model` 注意)**:`POST /stocks/{ts_code}/analyze` 与 `/analyze/async` 前端有两份相同 method+path 调用(类型一致),后端单一 `response_model` 即可。

**删前铁律 + 双向验证**:后端删任一端点前以本条"端点也死"清单为准、按 method 粒度核对,绝不抽地毯;`response_model` 化完成后,前端对 16 个 zod 端点 + 删并影响面 smoke 一遍回填本条。

**双向验证回填(2026-06-23,Phase 1+2 并 master 后)**:前端**静态终验通过**——① 16 个 zod schema 文件自 P4 起未被动过(`556f70f`),叠加后端字节中性,safeParse 无变化、不降级;② 22 个已删端点 FE 调用 `grep` **全零命中**("已迁离"标注 100% 准、无漏判);共享路径死 method(`POST /tasks`、premarket-generate 同步、event-driven 同步、裸 `GET /events`)FE 侧已无,只剩 `/async` 活变体;live sibling 全在且方法对(`GET /tasks`+`/{id}`+`/cancel`、`/events/by-stock·impacts·chains`、`/stocks/{ts_code}/analyze(+/async)`、各 `/async`、cash-flows)。**结论:FE 侧零 404 风险。** 运行时 smoke(打活接口)待本地后端起来补,但 no-404 为 grep 实证、safeParse 为字节中性保证,置信高。

**运行时 smoke 回填(2026-06-23,本机 master)**:本机 `127.0.0.1:8000` 后端 + Vite `127.0.0.1:5173` + 登录会话实测通过。FE-HANDOFF-026 所列 zod/parse 端点全量 safeParse/parse 绿、无 partial/降级;七页关键路径(Today/Market/Discover/Portfolio/Studio/Ops/Symbol)浏览器 Network 复跑 **API 404=0、API 5xx=0、console error=0**;live sibling 探活全 200(`GET /tasks`、`GET /tasks/{id}`、`POST /tasks/{id}/cancel`、`/events/by-stock|impacts|chains`、`/stocks/{code}/analyze(+/async)`、`/reports/premarket/generate/async`、`/workflows/event-driven-report/async`、`/news/postprocess/backfill/async`、`/quant/factors/bench`、`/quant/backtest/runs`、`GET/POST /investment-accounts/cash-flows`、`/trade-journal/analyze`)。运行前本地 TimescaleDB 因 `report-readiness/scan` 大量分区访问触发 `max_locks_per_transaction` 上限,已仅在本机调到 `1024` 后完成终验;不涉及前端契约变更。

**Phase 3 前端侧终验回填(2026-06-23,本机 master)**:`response_model` 覆盖 110 as-T 端点后,前端运行时终验通过。七页关键路径(Today/Market/Discover/Portfolio/Studio/Ops/Symbol)浏览器 Network 复跑 **API 404=0、API 5xx=0、console error=0**;FE-HANDOFF-026 zod/parse 边界复验全绿(本轮实打 15 个 HTTP 检查,覆盖 16 个 zod/schema 边界,均无 partial/降级);as-T 代表端点抽查 **52/52 渲染保真**(Portfolio 金额/盈亏/风险、Quote/Hot/FundFlow、Reports/Tasks/LLM、Ops 健康/调度/标的/审计、Symbol 日线/财务/技术/龙虎榜、Events chains/impacts/by-stock)。数值字段保持 number、时间戳可解析、嵌套数组/对象完整;未发现 Phase 3 `response_model` 非中性问题。本轮 `research/stocks/{code}/signals` 首次受东财 cooldown 502,按外部源瞬态重试后 200 且渲染结构通过。

---

## FE-HANDOFF-028 · `/analytics/stocks/{ts_code}/factors` 新增新鲜度五态字段(PM-3b 子项1)

**变更(2026-06-24,`700eeed`)**:`/analytics/stocks/{ts_code}/factors`(默认 `include_external=false`)由 per-request live 算改为**读物化快照**,响应 `data` 在原 FactorSnapshot 字段基础上**新增 4 个新鲜度字段**(契约**只增不删**,原因子分/结构字段逐字节不变):

| 字段 | 类型 | 含义 |
|---|---|---|
| `data_as_of` | `string \| null`(date `YYYY-MM-DD`) | 快照所反映的数据交易日(as-of) |
| `latest_data_date` | `string \| null`(date) | 当前最新可用数据交易日(daily/daily_basic/adj_factors MAX) |
| `generated_at` | `string \| null`(ISO datetime) | 快照算出时刻 |
| `freshness` | `string` 枚举 | `fresh` \| `stale` \| `computing` \| `missing` \| `error` |

**五态渲染(前端动作)**:
- **`fresh`**(`data_as_of == latest_data_date`):正常渲染,可标"最新"。
- **`stale`**(`data_as_of < latest_data_date`):**渲染旧快照 + 明确"数据较新、刷新中"降级标**(后端已异步刷新,不阻塞;**绝不当最新展示**)。
- **`computing`**:快照刷新在途 → 渲染 loading/计算中(`factors=[]`、`composite_score=null`);可短延后重拉。
- **`missing`**:暂无快照且无法入队 → 渲染空态"暂无因子快照";可重试触发。
- **`error`**:读异常 → 错误态。

**前端需做**:zod schema 给 `/factors` 加这 4 个字段(`freshness` 用 enum、其余 nullable);按 `freshness` 走五态(可复用现有数据五态 token);`stale` 必须有可见降级提示。**时间窗口**:本子项合并后即生效;前端可先按 `freshness` 兜底(未识别值当 `fresh` 不报错),五态 UI 排期跟进。

**Addendum(PM-3b 子项2,`ec9eacd`)· 组合风险端点同带新鲜度**:`/analytics/portfolio/risk-exposure` + `/analytics/portfolio/risk-snapshot`(及 account `/risk`)的 `data` 同**新增** `data_as_of`(string\|null date)/ `latest_data_date`(string\|null date)/ `freshness`(`fresh`\|`stale`,组合 = 各持仓因子 min as_of)/ `factor_snapshot_fallback_count`(int,物化覆盖信号:多少仓走了 live fall-back,高=因子快照刷未跟上)。前端:同 `/factors` 五态处理(组合只 fresh/stale);`stale` 标降级;`fallback_count` 可选展示为"部分实时计算"。契约只增不删,原风险字段不变。
---

## FE-HANDOFF-029 · `/analytics/portfolio/attribution` 新端点（归因 wire，前端 hook re-point）

**状态：CURRENT UI/WIRE CLOSED；`ATTRIBUTION-SNAPSHOT-V1-A` BACKEND INTERNAL SHADOW AUTHORIZED / FRONTEND HOLD（2026-07-25）**。现役字段和前端消费已经交付，不能倒退成“功能未实现”；K-35 同步重型 GET 的 R5/R1 路径未通过真实发布门，未来运行架构已裁为 owned snapshot + async refresh。Entry 已 COMPLETE，后端只获准实现新存储、输入版本、fenced worker 与 ADMIN shadow；现役普通用户 GET、普通用户 refresh、公开 response model和前端 wire 均必须保持逐字兼容。该 initiative 与组合容量完全独立，不得合并登记或互相阻塞。

**变更（2026-06-27，`704a607`）**：新增 `GET /analytics/portfolio/attribution?account_id=&start_date=&end_date=`（`account_id` 必填；`start/end` 可选、默认 trailing 12 月）。把工作引擎 `build_attribution_report`（PA-5-5 PIT 归因，旧端点是 DM-3 Phase2 清掉的死路由、引擎从未 wire）接到 per-account 端点：回放 `account_trades` 各月末 → 市值权重 → 引擎 → adapter。

`data` envelope `Attribution`（snake_case、**数值已 ×100 = percent**、匹配现有 `attributionSchema`）：

| 字段 | 类型 | 含义 |
|---|---|---|
| `available` | `bool` | 有无可用归因（缺持仓/RM/specific → false） |
| `window` | `string \| null` | `"YYYY-MM-DD ~ YYYY-MM-DD"` |
| `factors` | `[{name:string, contribution:number, t_stat:null}]` | 因子贡献（percent）；`t_stat` 恒 `null`（linking 不产、不编造） |
| `specific_return` | `number \| null` | 选股/特异收益（percent） |
| `total_excess` | `number \| null` | 总超额（percent） |
| `residual` | `number \| null` | 残差（percent、**透传未假装归零**） |
| `note` | `string` | 缺数据期/残差说明 |

**DE-FAB**：`available:false` 时 `factors=[]`、各 metric `null`、`note` 给原因（不造假 factors）。

**当前前端终态**：`usePortfolioAttribution` 已 re-point 到 `/analytics/portfolio/attribution` 并传 `{account_id}`；既有归因字段已由 `PortfolioAttribution` 消费，`available:false` 继续走空态。安全回退只撤未部署 R5 pack，不删除端点、字段或现有 UI。

**架构重裁（2026-07-23·K-35）**：撤销“继续把同步 GET 压到预算内即可发布”的路线，不实现 direct-row 快路，也不放宽开发准入线。目标契约见 `CONTRACT-FINAL K-35`：默认窗口改为上海今日向前 365 自然日；GET 只读匹配 identity/input-version 的 last-good snapshot，miss 诚实 unavailable，绝不同步现算或派任务；新增显式 `POST /analytics/portfolio/attribution/refresh` 走 owned TaskRun。失败不覆盖 last-good，availability 与 freshness 二维表达，stale 必须可见。

**Phase A 边界**：后端内部可新增 ADMIN `POST /admin/analytics/portfolio/attribution/snapshot-refresh` 进行单 identity 影子计算；它不是前端契约，前端不得调用、生成 hook 或加入生产调用。Phase A 必须以冻结 internal/public SHA 做 shadow 0 diff，并保持当前普通用户 GET 的 HTTP bytes、OpenAPI 与 SQL 形不变。

**未来前端动作（随 Phase B 独立授权，当前不得抢跑）**：在 `attributionSchema` additive 接入封闭 `snapshot{availability,freshness,data_as_of,generated_at,last_attempt_at,last_attempt_status,input_version,methodology_version,error_reference,coverage}`；页面必须先按 availability/freshness 展示 complete/partial/unavailable 与 fresh/stale/unknown，再允许后端向普通用户返回 stale last-good。显式刷新按钮调用新的普通用户 refresh POST 并复用 TaskRun 轮询；不得在浏览器端循环 GET 触发计算，不得只看旧 `available` 隐去 stale/partial。后端 Phase A 真核 PASS、shadow canonical 0 diff、积压为零且 Backend/Frontend Architect 另行锁 Phase B 后，前端才可开工；此前保持现状，不预造字段、不新增假刷新入口。

---

## FE-HANDOFF-030 · `/analytics/portfolio/rebalance` 新端点（调仓 wire，端点就位、前端去占位）

**变更（2026-06-27，`cc1cba9`）**：新增 `GET /analytics/portfolio/rebalance?account_id=&benchmark=&use_alpha=`（`account_id` 必填；`benchmark` 默认 `000300.SH`；`use_alpha` 默认 `false`）。PIT optimizer wire per-account：回放当前持仓权重 → `optimize_portfolio_as_of` → TCA → adapter。**默认纯风险 min-TE（无 alpha 声称）；`use_alpha=true` 走 composite_score（未验研究先验、整体标低置信）。**

`data` envelope `Rebalance`（snake_case、**数值已 ×100 = percent**、匹配现有 `rebalanceSchema`）：

| 字段 | 类型 | 含义 |
|---|---|---|
| `available` | `bool` | 优化器跑成否（infeasible/缺 RM → false） |
| `rows` | `[{ts_code, stock_name, current_weight, target_weight, diff, action}]` | 调仓表（percent）；`action`∈ 加仓/减持/维持/清仓（HOLD 带 0.5%） |
| `tca` | `[{label, value, unit}]` | 交易成本估算（佣金/价差/冲击/合计；**估算·非执行·低置信**） |
| `capacity` | `null` | **DEFERRED / BLOCKED BY CALIBRATION AND CONTRACT**——内部容量内核已在，但参数未标定、公开字段未裁定；当前主动不输出未校准容量数字（前端渲染占位） |
| `active_exposure` | `[{industry, weight, benchmark_weight, active}]` | 行业主动暴露（percent） |
| `note` | `string` | 「仅建议·不执行真实下单」+ TCA/容量/alpha 低置信标注 |

**DE-FAB**：`available:false` 时全空 + note 给原因；`capacity` 恒 `null`（不伪造容量）；持有的非 benchmark 成分股进 `rows` 标"清仓"（universe 约束、非个股看空）。

**前端需做**：① `useRebalance` hook 已打 `/analytics/portfolio/rebalance`、传 `{account_id}`——端点就位、占位退场即接入;② **空态渲染 `data.note`**（infeasible 的"为什么+怎么办"actionable 诊断、替/补通用文案——否则诊断到不了用户）;③ 行 `note` → tooltip/badge（off-benchmark 清仓标注"universe 约束、非看空"）;④ 顶层 `risk_model_date`/`as_of` → `SourceBadge` 新鲜度行（"风险模型基于 X"）;⑤（后续）`turnover_max` slider（集中账户放宽换手一步到位）。**契约新增字段（`cd526d5`，`rebalanceSchema` passthrough 兼容、只增不删）**：`Rebalance.as_of`/`risk_model_date`、`RebalanceRow.note`、可选 query `turnover_max`(0–2)。**时间窗口**：后端 `cc1cba9`+`cd526d5` 合并后即生效。

---

## FE-HANDOFF-031 · `/analytics/portfolio/backtest` 新端点（account 固定权重净值回测，hook/schema 已就位、re-point 即通）

**变更（2026-06-29，`c720d81`）**：新增 `GET /analytics/portfolio/backtest?account_id=&start_date=&end_date=&benchmark=&as_of=`（`account_id` 必填；`benchmark` 默认 `000300.SH`；`as_of`=持仓快照日、默认最新交易日；`start_date/end_date` 默认 end−~250 交易日/最新）。以 as_of 账户持仓权重为**固定权重**、窗内不调仓跑净值曲线（复用 research_portfolio backtest helper）。**同步**（Codex 真库实测亚秒级 p50 316ms、不撞 102s）。

`data` envelope `Backtest`（**数值 ×100=percent，但 sharpe 无量纲**、匹配现有 `backtestSchema`、`_ALLOW` passthrough）：

| 字段 | 类型 | 含义 |
|---|---|---|
| `available` | `bool` | 跑成否（空持仓/窗内无价 → false 诚实空洞） |
| `metrics` | `[{key, label, value, unit}]` | 总/超额/年化收益、最大回撤、年化波动（`unit="%"`、value 已 ×100）+ 夏普（`unit=""` **无量纲、勿再 ×100**）；**缺指标跳过不编 0** |
| `equity` | `[{date, value}]` | 净值点（ready 起点 1.0；partial 见下） |
| `benchmark` | `{ts_code, equity:[{date,value}], summary}` | 基准净值曲线（数据缺 → `summary.note`、不编） |
| `coverage` | `{status, missing_count, missing_codes, by_code}` | `status`∈ ready/partial/no_data |
| `positions` | `[{ts_code, stock_name, weight, data_points, status}]` | 持仓权重（小数）+ 每股数据点/覆盖状态 |
| `cash_weight` | `float\|null` | 现金余项（1−Σ持仓权重；固定权重、不计收益） |
| `provenance` | `{data_start, data_end, as_of, benchmark}` | **`data_start`=实际数据起点、可能晚于请求 `start`** |
| `params` / `note` | | 回测参数 / 说明文案 |

**DE-FAB**：`available:false` 时全空 + `note` 给原因（"回测不可用:{reason}"）；`provenance.data_start` 是真实起点（数据不足时诚实晚于请求 start，不假装从所选日起）。

**前端需做**：① `useBacktest` hook 已打 `/analytics/portfolio/backtest`、传 `{account_id}`——hook/schema 就位、占位退场即接入；② **空态渲染 `data.note`**（`available:false` 的"无持仓/窗内无价"）；③ **`coverage.status=="partial"` 必须提示**「N 股无数据、净值曲线不含其权重、仅供参考」——partial 时 missing 股权重蒸发、净值起点≠1、绝对值失真（比率仍对），不提示会让用户误读；④ `provenance.data_start` → 显示实际回测起点（"回测自 X 起"、可能晚于所选 start）；⑤ **sharpe 渲染勿 ×100**（已无量纲）。**时间窗口**：后端 `c720d81` 合并后即生效。

---

## FE-HANDOFF-032 · `/analytics/report-readiness/scan` light 模式 `current_price` = 收盘价 as-of（非实时）

**变更（2026-06-29，task#14 修D `f5dddc0`）**：scan 批量就绪度扫描改走 `light` 路径（跳过单股重服务/外呼扇出、latency 大降）。**副作用**：scan 行的 `summary.current_price`/`quote_time` 语义变化——

| 场景 | `current_price` 来源 | `quote_time` |
|---|---|---|
| **scan**（`/report-readiness/scan`、light） | **最新收盘价**（批量 context 的 daily_quote `close` 派生、收盘 as-of、**非实时**）；context 缺 → `null` | 最新 **trade_date**（收盘日，如 `2026-06-26`） |
| 单股（`/report-readiness/{ts_code}`、full） | 实时价（腾讯外呼，不变） | 实时戳（含 `T`，如 `2026-06-26T15:00:00`） |

**前端需做**：scan 列表展示 `current_price` 时**据 `quote_time` 标注「收盘价 · {date}」、不显示成实时「现价」**（quote_time 为日期 `YYYY-MM-DD`、无 `T` → 即收盘 as-of）。readiness 核心字段（`grade`/`blocking`/`score`/`composite_score`/`missing_factors` 等）**完全不变**（已证 light vs full 逐字段等价）。**时间窗口**：后端 task#14 修D 合并后即生效。

---

## FE-HANDOFF-034 · 涨停板池新端点（涨停/炸板/昨日涨停·on-demand·短 TTL）

**新增（2026-07-01·`384da09`+`521174d`·Codex 真源验过 zt/zb/yesterday 三档）**：`GET /market/limit-up-pool?date=YYYYMMDD&tier=zt|zb|yesterday`——A 股涨停复盘。auth 跟同族（全局 deny-by-default·非 public）。源=东财 push2ex（梯队/封单）+ THS（题材），on-demand + 服务内 Redis 短 TTL 45s（盘中实时变、非日 TTL）。`tier`：`zt`=今日涨停池 / `zb`=炸板池 / `yesterday`=昨日涨停；`date` 缺=当日。

**顶层字段**：`date`/`tier`（回显）、`count`（`int|null`·**源异→null 别显 0**）、`tc`（`int|null`·服务端声称总数·透明）、`available`（bool·degraded→false）、`degraded`（bool·源异标）、`items[]`、`fetched_at`（ISO）、`as_of_note`（盘中/源异说明）、`sources`（{pool:eastmoney_push2ex, reason:ths_10jqka或null}）、`reason_available`（bool·THS 题材是否 merge）。

**items 逐条**（东财池）：`ts_code`(XXXXXX.SH/SZ)、`name`、`price`(**已÷1000·元**)、`pct`(涨跌%)、`limit_days`(连板)、`first_seal`/`last_seal`(首/末封 HHMMSS)、`seal_fund`(封单额·**元**)、`break_times`(炸板)、`industry`、`turnover`、`float_mv`；+ THS(reason 可达时)：`reason_type`(题材原文)、`limit_up_type`(一字/换手/T字)、`suc_rate`(封成率0-1)、`first_limit_up_time`、`reason_source`。

**前端诚实态消费（必读·后端 DE-FAB 已守、前端别倒退）**：
1. **degraded/available**：`degraded=true` 或 `count=null` → 该档「源异·暂不可用」(显 `as_of_note`)、**绝不显 count=0**（源端 `tc>0` 说明有数据只是没返、显 0=造假）；`tc=0` 且 items 空 = 该日真无记录（合法）。
2. **reason_available=false** = THS 当日题材源未返回（盘后才更新、非 bug）；此时 items 无 `reason_type`、题材列 degrade（不塞假题材）。
3. **as_of_note**：盘中快照——炸板/连板/封单收盘前会变、**别标终值**。
4. **题材=平台标注、非因果**：只显 `reason_type` 原文，不渲染成「因 X 涨停」因果断言。
5. **单位**：`price` 已÷1000（元）、`seal_fund` 元（非万元）。
6. **`zb` 炸板池 `seal_fund=0` 正常**（炸板=未封住、无封单额）。

真源验实测：`tier=zt` 152 条 / `zb` 74 条 / `yesterday` 141 条、字段 sane。前端三档可直接接。

## FE-HANDOFF-035 · 龙虎榜席位新端点（营业部买卖席位 + 游资追踪）

**新增（2026-07-02·`5921ef6`+`16c078c`·Codex 真源验·⑲）**：龙虎榜营业部席位明细。源=东财 `RPT_BILLBOARD_DAILYDETAILSBUY/SELL`（走 Part B 节流）、存表 `ts_dragon_tiger_seats`（盘后 sync 保鲜 + on-demand 随查随填）。auth 跟同族。
- `GET /market/dragon-tiger/seats?ts_code=&trade_date=`（`trade_date` 省→该股最近上榜日）→ `{buy:[...], sell:[...]}`，每席位：`seat_name`（营业部原文）、`buy_amt`/`sell_amt`/`net`（**元**·前端可 ÷10000 转万元）、`seat_rank`(1..N)、`is_institution`（`OPERATEDEPT_CODE="0"`=机构专用·按标记不猜）。
- `GET /market/dragon-tiger/desk?seat_name=`（**游资追踪**）→ 某营业部跨股跨日上榜记录。
**诚实态**：席位名原文透传、**非因果**（不渲染成「因 X 买入所以涨」）；金额单位元；源挂→诚实空；龙虎榜收盘后发布、当日固定。
**⚠️ 单边榜诚实展示（2026-07-02 真源验·必读）**：部分上榜日**只有买方或只有卖方席位**（如「融资买入榜=当日融资买入量达总成交 50%+」是**买方单边榜、东财本就无卖方席位**）——`buy` 非空 / `sell` 空是**真源口径、非缺数据**。前端遇一侧空须显式标「仅披露买方（融资买入榜）」或「本上榜类型无卖方席位」，**不得 pad 伪席位、不得当加载失败**。全 2021 有 85 个此类买方单边日（`summary_sell=0`）。
**数据填充**：going-forward 盘后 sync + **全 2021 历史已回填完成（2026-07-02·1,003,378 行/2021-01-04→2026-07-01）**；北交所 `920`/沪 B `900` 后缀错配 bug 已修（见 DT-SEATS-SUFFIX-FIX）；未回填到的 on-demand 随查随填。

## FE-HANDOFF-036 · 三个新端点补登（前端未提过·此前入口偏弱/缺·交接对账补）

**背景（2026-07-02·交接审计发现前端可能没接）**：下列后端新端点已上线，但此前只埋在 BE-HANDOFF-013 长裁定块内、入口弱，前端 `web/src/api` 目前零/漏调用。集中告知：

1. **`GET /quant/backtest/runs?ts_code=&status=&limit=&offset=`（回测历史列表）✅ 已上线（`596b29c`）** —— **纠正 `FE-HANDOFF-033` 的「405 只 POST」过气结论**（列表端点现已存在、不再是 405）。返 `{rows:[run_id/run_at/ts_code/strategy/params/start_date/end_date/samples/trades/win_rate/total_return/annual_return/max_drawdown/sharpe/final_equity], total, limit, offset}`；`ts_backtest_runs` 仅存成功回测=completed、`status≠completed` 返空（在飞/失败走 `GET /tasks`）。**前端请加 `useBacktestRuns` 列表 hook**（`quant.ts:89` 的 405 注释已过气）。
2. **`GET /market/daily-quotes/batch?ts_codes=a,b,c`（批量日线·≤50）✅** —— 一次拉多股最新日线（自选 spark 批量、免逐股 N 次）。
3. **`GET /analytics/portfolio/valuation-percentile?account_id=`（组合估值分位）✅** —— Σ权重×个股 pe/pb/ps/dv 分位 + `coverage`/`coverage_by_metric` 诚实标（基于 X% 市值·缺数据股剔除重归一）。

均 auth 跟同族。前端据此接入。

---

> 后续后端若有影响前端的契约变更，在此新增 `FE-HANDOFF-*` 条目（字段增删、状态码调整、端点废弃等），并注明前端需要的动作与时间窗口。

---

### FE-HANDOFF-036 〔CONTRACT-CHANGE〕K-5 定向新闻降级为 `GET /news?ts_code=`·FE-7 徽标改关联强度档

- 状态：**OPEN**（2026-07-06·架构师裁定·随 A-3-FIX-2）
- 背景：A-3 定向新闻真库 gate 暴露——定向个股新闻 provider 每条 item 自标 `related_ts_codes`(0.95)，`targeted_fetch`(0.92) 被链接合并规则恒吞、真实定向流永落不出 `targeted_fetch` canonical 行。裁定：**provenance(怎么发现) 与 confidence(多可信) 正交**、不在一个档位竞争；且「定向 vs 被动」对用户**零决策价值**。
- 契约变更（FE-7 据此改）：
  - **数据源**：候选池/持仓新闻 = **`GET /news?ts_code=`**（参数已有·范围查询）。`match_method=targeted_fetch` 过滤参**保留但请勿依赖**（真实定向流不落该 canonical 值）。
  - **徽标改维度**：删「定向流」文案；改**关联强度档**——`confidence≥0.9`「确定关于它的」/ `0.85`「提到它的」（confidence 驱动·数据现成·可选）。
  - **不需要**前端做 jsonb channels 筛选 / GIN（后端不提供该出口；定向可观测走运维侧 run 统计）。
- 前端动作：FE-7 spec 终态在 `docs/plans/FRONTEND-MASTER.md` FE-7 条目(契约=`CONTRACT-FINAL.md` K-5);波次 3 落地按此、不新建「定向新闻」独立流。

### FE-HANDOFF-037 〔DATA-READY〕FE-7 行级强度档所需 `matched_stocks` 投影三路径就位

- 状态：**OPEN**（2026-07-09·合 `86eb767`·无迁移·交付 FE-HANDOFF-036 强度档所需数据）
- 背景：FE-HANDOFF-036 的关联强度档需要**每行 confidence**。核实发现投影**早在主路径**(`GET /news?ts_code=` → `matched_stocks` 已带)，但 `match_method`/theme/空表 fallback 三路径**不投**——FE-7 定向小节(`?ts_code=&match_method=targeted_fetch`)此前拿不到 confidence。`NEWS-LINK-CONFIDENCE-PROJECT-001` 已补齐三路径。
- 契约（`CONTRACT-FINAL.md` K-5 已形式化）：
  - **`NewsRow.matched_stocks`**（已在契约）inner shape 钉死 `{ts_code, name, relation_type, match_method, confidence}`；**恒为数组**——无链 = **空数组 `[]`**（非 null / 非缺字段）→ **FE zod `.array()` 非 `.array().optional()`**。
  - **行级强度档**：FE 取当前 `ts_code` 的条目、按 `confidence` 套档（`≥0.9` 确定关联 / `≥0.85` 提及关联）；同一 `(news, ts_code)` 可有多 `relation_type` 链 → 取该 ts_code 下 **max confidence**。
  - **`?ts_code=&match_method=targeted_fetch`** 现返全链 confidence（match_method 只 gate 哪些 news 出现、不裁剪 matched_stocks）。
- **注意（别假设穷尽）**：主 `?ts_code=X` 路径 matched_stocks **只含 X 的链**（JOIN 按 ts_code 过滤），缺口三路径 **show-all**（含该 news 全部链）。FE **一律按当前 ts_code 查条目**、**别假设 matched_stocks 穷尽或跨路径一致**——只需当前 ts_code 的 confidence，两种路径下都在。
- 前端动作：FE-7 波次 3 从 `matched_stocks` 派生行级强度档（取代块级「定向」徽标）；zod 用 `.array()` 恒数组。

### FE-HANDOFF-038 〔RENAME·heads-up〕factor-history summary 的 B 路径 composite 因子改名 `composite_score_pit4`

- 状态：**INFO**（2026-07-09·合 `93089fa`·治理清理·**非破坏·非 K 契约**）
- 变更：`GET /analytics/stocks/{ts_code}/factor-history-summary` 里 **B 路径（`source=factor_history_asof`·4 维 PIT·权重 valuation .30/liquidity .15/momentum .35/data_quality .20）的 `composite_score` 因子名 → `composite_score_pit4`**。消除与 A 路径（`factor_service`·5 维 `FACTOR_WEIGHTS`）的 `composite_score` **同名双义**。存量 4M 行已改名（Codex real-env·A 路径 368 行零变动）。
- 前端动作：**如前端显示该因子名或按名过滤/映射 B 路径 composite**，改用 `composite_score_pit4`；纯透传因子名列表则**无需改**（端点自动返新名）。A 路径 `composite_score`（5 维·`factor_service`，如 rebalance/研判展示）**不变**。

### FE-HANDOFF-039 〔SECURITY·收紧〕6 个运维/备份端点收紧为 admin-only（FINAL-AUDIT F-001 修复）

- 状态：**ACTION**（2026-07-10·合 `e9cf001`·P0 安全修复·三态矩阵验通）
- 变更：以下 6 端点原「登录即通」，现补 `Depends(admin_user)` = **admin-only**（非 admin USER 现返 `403 {"detail":"admin permission required"}`）：`GET /market/sync-jobs` · `GET /admin/data-sources/health` · `POST /admin/data-sources/health/run` · `GET /backup/list` · `POST /backup/database` · `POST /backup/export-table`。
- 背景：FINAL-AUDIT F-001 实测普通 USER 可打这些运维/备份口（P0 越权）。收紧是**设计意图·非后端回归**。
- 前端动作：**确保只有 admin 面（Ops 齿轮入口·本就 admin）调这 6 口**；若有任何**非 admin 用户可见的**数据源健康 / 备份 / sync-jobs 入口，会开始收 403 → **应移除或 gate 到 admin 面、不要重试**（这些数据非 admin 不该可见）。Ops 页本就 admin，正常无影响。

### FE-HANDOFF-040 〔CONTRACT·合账〕K-4/K-5 契约保真修复 + evidence 新 kind（读码维一批·前端 zod 对齐）

- 状态：**ACTION**（2026-07-10·读码维一批 K45 契约修复车合入·真库门 P-13~P-17 全 PASS·无迁移影响前端）
- 背景：Codex 以 `CONTRACT-FINAL.md` 为基准真 HTTP diff（K-1~K-5），发现四处契约漂移已修，前端 zod 半边合账。逐条：
  1. **K-4 evidence kind 补枚举**：`evidence_refs.kind` 实测 ACTIVE 出现契约外 **`corporate_action_successor`**（公司行动继承·并购/更名后继承标的）；`concept_board` 实测 0 未落契约。→ **前端 zod evidence kind 枚举补 `corporate_action_successor`**（原 4 值 `investor_qa|ir_record|announcement_mention|news_cooccur` + 此值 = 5 值；`CONTRACT-FINAL.md:55` 已补）。
  2. **K-5 `matched_stocks` 全链 + 五键全非空**：此前 `GET /news/holdings` 与 `?ts_code=` 路径的 `matched_stocks` **恒空 / 只投当前股 / 三键**；现修为**恒五键 `{ts_code,name,relation_type,match_method,confidence}` 全非空、投该 news 全部链**（不再只当前股）。**`name` 三级兜底 `COALESCE(link 名, 元数据名, ts_code)`**——无元数据的 ETF（如 `510140.SH`）**`name` 会等于 ts_code**（诚实回退·非 null·非造假）。→ 前端 zod `name: string`（非 nullable）可放心；ETF 名显示为代码属预期。
  3. **K-5 组合过滤 400（flag）**：`GET /news?theme=X&match_method=Y` 组合此前**静默吞 match_method**（把定向流子集伪装成 theme 全集），现**显式返 `400 {"detail":"theme 与 match_method 暂不支持组合过滤"}`**。→ 前端**不要同时传 theme + match_method**；**若 FE-7 溯源确需「主题内按渠道过滤」**，回 BE-HANDOFF，后端加 theme 路径 EXISTS 支持（现按裁定先 400 止吞参）。
  4. **`news_stock_links.metadata.channels` 恒记**：channels（关联渠道数组）此前覆盖率仅 0.0285%（升档/revision 重建会灭 channels），现**跨写口并集 + 存量回填 193→676142 全覆盖**。→ 前端若消费 channels 现可依赖其恒在。
- 前端动作：zod 补 evidence kind `corporate_action_successor`；确认 `matched_stocks.name` 按 `string` 处理（ETF=代码）；避免 theme+match_method 组合传参（需要则回 BE-HANDOFF）。FE-7 溯源全档消费此契约。

### FE-HANDOFF-041 〔BUG·急〕4 条前端坏调用（URL 错·三用户流实际断·msw mock 掩盖测试全绿）

- 状态：**CLOSED**（2026-07-11·三流真环境全闭环 + ④ 走 K-6 收口·台账「FE-HANDOFF-041 三流打通」段全绿）——①加仓 `POST /investment-accounts/{account_id}/trades`(前端补 `direction→side` canonical `toTradeSide`·买入 BUY/卖出 SELL 双向·200+副作用) · ②backfill 裁 c 前端删按钮(无统一路由·FE-HANDOFF-043)·catch-up/async 200 保留 · ③`PUT /scheduler/jobs/{name}/toggle` 200 状态真翻转 · ④trade-plans confirm = K-6 confirm-simulate 已上线+前端联调 6 项 PASS(FE-HANDOFF-042/044)。原状态：ACTION（2026-07-10·读码维二批孤儿端点差集撞出·非后端回归·前端 URL 与后端路由不符）。
- 背景：后端二批审计做 296 路由 ↔ 前端调用差集时撞出 4 条前端打不通的调用——**msw mock 掩盖了 405/404**、测试全绿但真环境断。逐条：
  1. **加仓断**：前端 `POST /investment-accounts/trades` → 后端**只有 `POST /investment-accounts/{account_id}/trades`**（集合路径 `/trades` 仅 GET）。前端 `useAddTrade` 真打必 **405**。→ 前端补 `account_id` 路径段。
  2. **运维同步断（两条）**：ops 同步两调用少 `/async` 后缀 → 前端补 `/async`（后端为异步版）。
  3. **调度开关断**：`PUT /scheduler/jobs/{name}` → 后端为 `.../{name}/toggle`。前端补 `/toggle`。
  4. **确认执行断**：前端 `POST /trade-plans/{id}/confirm` → **后端无此路由**。→ 需前后端确认：若「确认执行」走别的路由，前端改 URL；**若确实缺此后端能力，回 BE-HANDOFF 后端补**（本条后端待前端确认语义后定）。
- 前端动作：**1~3 前端修 URL**（后端路由是对的、前端拼错）；**移除/修正 msw 对这些路径的宽 mock**（它掩盖了真错）；**第 4 条**回 BE-HANDOFF 说明「确认执行」预期语义，后端确认是补路由还是前端改。加仓 / 运维同步 / 调度开关三个流现在真环境是断的，优先修。
- **前端回执（2026-07-10·架构师·`FE-QA-FIX-URLBUG` 已合 `0bd727e`）**：①②③ URL 已修（`/investment-accounts/{account_id}/trades`、`/admin/data-sync/{action}/async`、`/scheduler/jobs/{name}/toggle`）+ MSW 三条 mock 全改镜像真 route（治「宽 mock 掩盖」病根）；①加 `accountId==null` 诚实 reject 防御。**⏳ 硬性真核**：三流真打通 405/404→200 必须真环境证（MSW 证不了、正是本 bug 教训），攒 Codex。**④**：已收后端裁定——后端补 `POST /trade-plans/{id}/confirm` confirm-simulate（`execute:true`→400 拒·红线焊后端），前端已回传模拟结果字段清单（A 结果标记/B 校验明细/C 标的上下文/D 预估预览），候后端出 endpoint spec、前端 `FE-QA-CONFIRM-SIMULATE` 据终态接。

### FE-HANDOFF-044 〔答复 BE-HANDOFF·confirm-simulate 写-日志语义〕confirm 不写·写入是独立第二步·verdict 前端 gate 为主

- 状态：**CLOSED**（2026-07-11·前端答定三点·后端零改·confirm-simulate 全线收口）——前端选 (a) finalize=`PATCH /trade-plans/{id}`（DECIDED 联动已 wired·`update_trade_plan:204-208` status 离开 DRAFT 即 `advance_stage_safely→DECIDED`）· verdict=block 前端 gate（proportionate·不后端硬 gate·high-bar 留 execute:true→400）· confirm invalidate 移除。**PATCH 细节**：body `{status:<非DRAFT·如 ACTIVE>, plan_price, stop_loss_price, take_profit_price}`——★委托价列名=`plan_price`(非 confirm 请求里的 `price`)·止损/目标同名·均在 `TRADE_PLAN_PATCH_COLUMNS` 白名单;status 必须离开 DRAFT 才触发 DECIDED(只改价不改 status 不推进)。
- **后端事实**：`POST /trade-plans/{id}/confirm` **纯模拟、零写口**（`trade_plan_confirm_service` 仅 `get_trade_plan` 读 + 纯算，全模块无 INSERT/UPDATE/persist）。→ **① 前端 `useConfirmTradePlan` invalidate decision-journal 的假设=假、应移除**（confirm 不 mutate，无需 invalidate）。
- **② 两步分离·写入走独立 endpoint**：现有 trade-plan 写路径 = `POST /trade-plans`（建 plan=决策记录）· `PATCH /trade-plans/{id}`（改/推进状态）· `POST /trade-plans/{id}/link-trade`（记已成交）。「写入决策日志」映射哪个，**取决于你「写入」的语义，请澄清**：
  - **(a) finalize 已有 plan**（confirm 用的是已建 DRAFT plan，写入=保存弹窗改的 price/stop/target + 推进状态）→ `PATCH /trade-plans/{id}`，够用、后端零改。
  - **(b) 新建决策记录**（写入才落 plan）→ `POST /trade-plans`（confirm 前 plan 从哪来？若 confirm 前已 POST 建 DRAFT，则实际是 a）。
  - 你说清「写入决策日志」= finalize 已有 / 新建，我确认对应 endpoint 够用还是需补。
- **③ verdict=block**：confirm 是 **advisory（不写、不拒）**。**建议前端 gate**（block → 禁「写入」按钮、不发写请求）为主。若产品要「block 绝不可入库」的后端硬保证，写入 endpoint 可加轻校验（重跑 confirm checks，block→400），但需你确认是否要这层——**默认前端 gate 足够**（写入本就用户显式二次动作）。
- 前端动作：移除 confirm 的 decision-journal invalidate；回传「写入决策日志」语义（finalize / 新建）；确认 verdict=block 用前端 gate（还是要后端硬 gate）。答定我给写入 endpoint 终态。

### FE-HANDOFF-042 〔答复 BE-HANDOFF·trade-plans confirm〕后端确认缺此路由·需补且焊死「仅模拟」安全红线

- 状态：**DECISION**（2026-07-10·答前端 BE-HANDOFF「trade-plans 确认执行路由缺失」·= FE-HANDOFF-041 第 4 条）
- 后端核查结论：trade-plans 现有路由 = `POST /trade-plans`·`GET /trade-plans`·`GET /trade-plans/{id}`·`PATCH /trade-plans/{id}`（仅状态机转换 DRAFT/ACTIVE/QUEUED/FILLED/EXPIRED/ABANDONED）·`POST /trade-plans/{id}/link-trade`（记录**已成交**真实交易）。**无 confirm、无 simulate/preview**；全后端**无任何模拟下单/paper-trading 能力**。→ **① 无现有路由承接「确认执行(仅模拟)」；② 后端确实缺，需补。**
- 裁定（安全红线焊进后端·非靠前端只传 `execute:false` 自律）：
  1. 补 `POST /trade-plans/{id}/confirm`，**仅模拟**：返 `{simulated:true}` + 校验结果 + 执行预览。
  2. **本终端是投研终端、非券商、无 broker 集成·后端绝不实现真实下单**——confirm **只 simulate**；**`execute:true` 直接 400 拒**（或不接受该参），把「绝不真实下单」写进后端契约与实现，不依赖前端自律。真实成交仍由用户在券商侧手工执行、走既有 `link-trade` 记录。
  3. 需先定 spec：模拟/校验/预览的**具体返回字段**（如 plan 完整性校验 / 标的有效性 / 价格合理性 / 预估成本 / 仓位影响预览）——**前端给期望字段清单，后端出 spec → 建 confirm-simulate 车**。
- 前端动作：确认上述「仅模拟、execute:true 拒」语义 OK；回传「确认执行」期望的**模拟结果字段清单**（前端要展示什么），后端据此出 spec 再实现。

### FE-HANDOFF-043 〔答复 BE-HANDOFF·data-sync backfill 触发〕无统一路由·backfill 分域·需定意图（连带定 3 dormant 任务命运）

- 状态：**CLOSED**（2026-07-10·前端选裁定 c：删 backfill 按钮及配套死物、catch-up 保留 → 3 个 backfill 僵尸任务确认无触发路径可删、归后端死码删车 `chore/deadcode-dormant-tasks`；R2「暂禁用」被此终态取代。逃生门=全史深回补走 C 型任务·留痕 `BACKEND_TECHNICAL §3.3`）
- 后端核查：**无 `/admin/data-sync/backfill/async`**。`catch-up` 是统一计划（`build_data_catchup_plan`·近期缺口），但 **backfill 分域**、各有独立路由：`POST /market/backfill/async`、`/news/postprocess/backfill/async`、`/news/theme-tags/backfill/async`、`/events/backfill-validation-history/async`、`/events/backfill-extraction-history/async`、`/events/backfill-market-signals/async`、`/analytics/announcement-insights/backfill`。→ **① 无统一路由承接「与 catch-up 对称的 backfill」。**
- **需前端澄清「backfill 按钮」意图，两条路**：
  - **(a) 某具体域**（如深度历史行情回补）→ **前端改 URL 到对应现存路由**（如 `/market/backfill/async`），后端零改动。
  - **(b) 统一深度回补**（与 catch-up 对称、跨域全史）→ **后端补 `POST /admin/data-sync/backfill/async`**（`build_data_backfill_plan`·编排跨域全史回补，纳入 `index_constituents_backfill`/`industry_pit_backfill`/`daily_backfill` 三任务）。
- **连带裁定（读码维二批 dormant 任务）**：这 3 个 backfill 任务 handler 在、但**从无 HTTP 触发路由**（本 404 即证）= 一直未 wire。→ 选 **(b) = wire 激活它们**（撤 dormant、保留）；选 **(a) 且产品不要统一深回补 = 确认无触发路径 → 可删**（满足读码维「无触发路径才删」条件）。
- 前端动作：**回传「backfill 按钮」意图**（某具体域 / 统一深回补）+ 产品是否要「统一深度历史回补」能力。**在此之前 backfill 按钮暂禁用不 ship 404 = 对**。定了我据此 (a) 给前端改 URL 或 (b) 出后端 `/backfill/async` + dormant 任务 wire 的 spec。
- **前端回执（2026-07-10·架构师·已排 `FE-QA-CONTRACT-K45`）**：①evidence kind 补 `EVIDENCE_KIND_LABEL` 中文映射（zod 本是 `z.string().nullish()` 无需改校验、只消 label 裸串）；②**`matched_stocks.name` 前端裁定保持 `nullish` 不收紧**——严格 `string` 一旦后端未来回归返 null 会令整个 newsRow parse 失败、承重新闻列表整段掉（parseOr 整包退空同族风险），容错零成本保承重，ETF name=ts_code 渲染侧 `name ?? ts_code` 兜底；③核前端无 theme+match_method 同传处（TargetedNews 只 match_method、赛道 digest 只 theme），暂无「主题内按渠道过滤」需求、如需再回 BE-HANDOFF；④channels 前端暂无消费点、informational。

---

### FE-HANDOFF-045 〔CONTRACT·语义变更〕仓位建议 `current_weight`/`target_weight_*` 口径：股票占比 → 资产占比

- 状态：**ACTION**（2026-07-12·公式科学性维修复车 G ④RS-5·后端已合 `e914fa0`·Codex 真库对拍 PASS）
- **变更端点**：`GET /analytics/portfolio/position-suggestions`、`GET /account-workspace/position-suggestions`（`PositionSuggestionResponse.suggestions[].current_weight` / `target_weight`·`response_models.py:596-597`·仍 percent）。
- **语义变（口径修正·非字段增删·schema 兼容）**：原权重在**股票市值空间**算（`current_weight = market_value / 总股票市值`）→ 修为**资产空间**（`current_weight = market_value / total_assets`，含现金）。恒等式 `asset_weight = stock_weight × current_equity_ratio`；`current_equity_ratio = total_value / total_assets`。上限比较（个股/行业超限）、gross、target 全走资产轴。**满仓账户（equity_ratio=1）退化=旧行为、数值不变；高现金账户数值变小**。
- **真库实证（Codex·2026-07-12）**：真高现金账户（资产 10076/股票 1076/现金 9000）`current_weight` **1.0000 → 0.1068**（=1076/10076）；对应建议 **REDUCE（误报个股/行业超限）→ WATCH（无超限 risk_notes）**。旧口径把纯股票占比当资产占比 → 高现金账户永远显示接近满仓、误触超限告警。
- **前端需做**：① 展示文案/tooltip 若写「占持仓比」需改「占总资产比」（现在含现金分母）；② 若前端有基于 `current_weight` 的本地阈值判断/进度条满格逻辑，确认按资产轴语义仍成立（满仓账户不变、高现金账户会显著变小，属正确）；③ 无需改 zod（字段/类型不变、仍 percent 数值）。
- **回填去处**：`FRONTEND-MASTER.md` 新条目（`FE-QA-RS5-WEIGHT-AXIS` 或并入现有仓位建议页任务）；本 HANDOFF 状态 ACTION→CLOSED 待前端回执确认展示口径已对齐。
- **前端回执（2026-07-14·架构师·→ CLOSED·零消费)**:position-suggestions 两端点**前端零渲染/零消费**;PortfolioRebalance 消费的是 rebalance 端点(不在 045 清单)——后端确认其权重**本来就是资产轴**(`account_holdings_weights` docstring 分母=total_assets·RS-5 只是把 position-suggestions 对齐过来)、前端 grep **零「占持仓比」误标文案**、纯 `<Num>` 无阈值/进度条 → **无强制返工**。可选打磨:PortfolioRebalance 列加「占总资产比」口径小注(仪器感·随触即修)。**CLOSED**。

---

### FE-HANDOFF-046 〔CONTRACT·诚实降级〕盘前简报 `sector_digests` 空数组两态化：加 `sector_digests_meta.degraded` 区分真无料 vs 故障空

- 状态：**ACTION**（2026-07-14·观测性维 O-A H3-1·后端 O-A 车中·契约见 `CONTRACT-FINAL` K-5）
- **变更端点**：`GET /reports/premarket/latest` 响应增补 `sector_digests_meta: { degraded: bool, degrade_reasons: [{ stage, reason }] }`（与 `sector_digests` 同源·premarket 报告恒有此 meta·其他报告不背此键）。**字段 additive、不动 `sector_digests` 本身**。
- **根因（数据诚实红线）**：现状 `sector_digests: []` 两义——「真无达标赛道（正常空）」与「LLM/解析/日历故障空」前端**看到完全一样**，无从分辨。后端写侧本已把 degraded 存进 sections JSON，但投影函数漏抽（O-A 修）。
- **前端需做**：① `sector_digests` 为空时**按 `sector_digests_meta.degraded` 分两态渲染**——`degraded:true` → 故障降级态（如「赛道简报数据源暂时不可用·稍后重试」+ 可选展开 `degrade_reasons`）；`degraded:false` → 真无料态（如「今日无达标赛道简报」）。**禁两态同文案**（否则诚实降级失效）；② zod 加 `sector_digests_meta`（`degraded: z.boolean()`、`degrade_reasons: z.array(z.object({stage,reason})).default([])`）·premarket 恒有、跨报告类型取 `.nullish()` 容错；③ 非空时行为不变（正常渲染 digests）。
- **回填去处**：`FRONTEND-MASTER.md` 新条目（并入盘前简报页任务）；状态 ACTION→CLOSED 待前端接入 + 后端 O-A 合并。
- **前端回执（2026-07-14·架构师·接入完·→ CLOSED）**:`FE-CONSUME-045-046` `8562dd1` 已合——`reports.ts` 加 `sector_digests_meta`(`degraded` 严格 boolean + `degrade_reasons[].default([])` + 对象级 `.nullish()` 跨报告容错)、**顺清旧单数死键 `sector_digest_meta`**(投影漏抽时代、从未发过);`SectorDigestSection` 空态两态(degraded→「数据源暂时不可用·稍后重试」+ reasons 折叠 / false→「今日无达标赛道简报」·**禁同文案**)、**修 degraded 吞非空 digests bug**(非空恒渲)、MSW 两态镜像。**真核 ✅**(2026-07-14 Codex real-env·真无达标 #291 degraded=false /「今日无达标赛道简报」+ 故障 #295 degraded=true /「数据源暂时不可用」·两态真后端触发非 MSW·console 0·清理对账残 0)。**全 CLOSED**。

---

### FE-HANDOFF-047 〔CONTRACT·覆盖率诚实化〕盘前简报 `sector_digests` 覆盖重构：每结构赛道恒有一条 + `status` 五态 + 双覆盖率

- 状态：**CLOSED**（2026-07-16·前端已接：五态分渲+双覆盖率·合 `e919d8e`·前端回执）（原 2026-07-15·SECTOR-DIGEST-COVERAGE task B·契约见 `CONTRACT-FINAL` K-5）
- **变更端点**：`GET /reports/premarket/latest`。**① `sector_digests` inner 加 `status`（五态枚举）+ `reason?`·`points` 可空数组**——**从「有观点才出现」改为「每个结构赛道恒有一条」**（结构覆盖 12/12 对用户可见）。**② `sector_digests_meta` 增** `structural_coverage:{covered,total}`（恒 12/12）、`evidence_backed_coverage:{covered,total}`（=`ready` 数·不设硬目标）、`llm_omitted:<number>`（模型质量哨兵）。
- **根因（数据诚实红线·「不伪造」装进覆盖率）**：现状「有观点才渲」→ 模型弃权/新闻不足的赛道**隐形**，用户看不到「扫了全部 12 赛道、哪些有信号哪些诚实弃权」；且后端一旦用 prompt 逼模型凑 12 赛道就是 DE-FAB。重构后：赛道诚实弃权（`no_actionable_signal`）≠ 系统漏掉（`llm_omitted`）≠ 引用不过（`invalid_citations`），用户与运维分得清。
- **前端需做**：① `sector_digests` 现每赛道恒有一条·**按 `status` 分态渲染**——`ready`→正常 digest；`no_actionable_signal`/`insufficient_news`→灰态「暂无可执行信号/证据不足」（**不是隐藏**）；`llm_omitted`→**更醒目**（我方质量警报·非正常空）；`invalid_citations`→「引用校验未过」。**★严禁沿用「空则隐藏」老逻辑**（否则结构覆盖对用户不可见=后端白做）；② zod：inner 加 `status: z.enum([...五态])`、`reason: z.string().nullish()`、`points` 可空；`sector_digests_meta` 加 `structural_coverage`/`evidence_backed_coverage`（`{covered,total}`）+ `llm_omitted: z.number()`；③ 建议顶部展示双覆盖率（「12 赛道全扫·N 个有实据观点」）让用户知道覆盖诚实。
- **回填去处**：`FRONTEND-MASTER.md` 新条目（盘前简报页覆盖率渲染）；ACTION→CLOSED 待前端接入 + 后端 B 合并。

### FE-HANDOFF-048 〔CONTRACT·数据来源诚实〕行业资金流 `GET /market/industry-fund-flow` 四级备胎链：`source_quality` 徽标 + 备胎口径红线

- 状态：**ACTION→CLOSED**（2026-07-15 开 · 2026-07-16 前端接入 `4460c29`·契约行见 `CONTRACT-FINAL` 变更登记 2026-07-15）
- 实况注（前端回执 2026-07-16）：实际消费面 2 个（原列 3——FundTab 走 `/quote/fund-flow` 独立端点·不消费本 shape）；Codex-DB 三态真核过。
- **前端回执（2026-07-16 · `4460c29`；遗留复验 PASS）**：zod 四态枚举 + `error/fetched_at/leader_pct_chg` nullish；`IndustryFundFlowTrust` 四态徽标(live/degraded_semantics/stale_cache/unavailable)两面复用；`main_net_pct` 备胎 null→「—」红线接入(禁显 0/自算)。**消费面订正 3→2**：`FundTab` 走 `/quote/fund-flow/{code}` 独立端点、不涉本契约，实际消费面 = `SectorHeatmap`/`MarketFlowTab`。后续 Codex-DB 已以真/隔离四态完成徽标、空态、新鲜度与 null 口径复验，本项全 CLOSED。
- **背景**：东财 `clist` 端点连接级风控（直连仍 1/5）→ 后端建四级链：`clist(主)→ 同花顺 hyzjl(一备)→ stockstar(末备)→ last-good cache(终兜底)`。数据不断流，但**备胎口径 ≠ 东财口径**。
- **变更端点**：`GET /market/industry-fund-flow`（additive）：① 响应加 `source`（`eastmoney_push2|ths_hyzjl|stockstar_fallback|none`）、`source_quality`（`live|degraded_semantics|stale_cache|unavailable`）、`error?`；`fetched_at` 转可空（`stale_cache` 径=原抓取时刻·非当前时刻）；② item 加 `leader_pct_chg?`（仅 hyzjl 径带）。
- **★口径红线（必须渲出·不渲=向用户伪装同口径）**：`source_quality != "live"` 时 `main_net_amt` **不是**东财「主力净额」口径（hyzjl=同花顺「净额」原义·stockstar 仅净额类）；`main_net_pct` 备胎径**恒 null**（后端不补造·前端**不得**拿 null 显 0 或自算冒充）。
- **前端需做（消费面 SectorHeatmap/FundTab/MarketFlowTab 三处）**：① 按 `source_quality` 渲来源/口径徽标——`live` 无徽标或「东财实时」；`degraded_semantics`→「备用源·口径近似」；`stale_cache`→「缓存数据 · <fetched_at 相对时刻>」（新鲜度必须可见）；`unavailable`→空态；② `main_net_pct` null 时该列显「—」不显 0；③ zod：加 `source`/`source_quality` 枚举、`error/fetched_at` nullish、item `leader_pct_chg` nullish。
- **回填去处**：`FRONTEND-MASTER.md` 新条目；ACTION→CLOSED 待前端接入（后端已合待真核）。

### FE-HANDOFF-049 〔CONTRACT·数据诚实〕盘前简报 `report_dates` 三时间口径 + `scope` 作用域：双徽标义务

- 状态：**CLOSED**（2026-07-16·前端已接：report_dates 口径徽标+scope 徽标·合 `e919d8e`·后端⑥真核 PASS 闭环·前端回执）（原 2026-07-16·PREMARKET-DATE-SEMANTICS·契约行见 `CONTRACT-FINAL` 变更登记 2026-07-16）
- **背景（红线级 bug 修复）**：07-16 盘前简报把 07-15 收盘行情写成「今日」（report 136·已撤回）；且调度产的系统公共报告（`user_id=NULL`）此前 `/reports/premarket/latest` 永远返回不了。
- **变更端点**：`GET /reports/premarket/latest`（additive）：① `report_dates` 三键：`report_date`（报告服务日）/`market_data_as_of`（行情·估值·涨跌幅截至=上一已收盘交易日·可 null）/`news_cutoff_at`（新闻截至时刻）；② `scope`：`"user" | "system"`（当天用户报告优先 → 回退最新系统公共报告 → 用户旧报兜底）。报告正文亦新增「## 数据口径」段（同源）。
- **前端需做**：① 报告头部渲**口径徽标**：「行情截至 {market_data_as_of}（上一交易日）· 新闻截至 {news_cutoff_at}」——盘前场景用户必须一眼看出行情是昨收非今日；`market_data_as_of` null 时不渲不造；② **scope 徽标**：`system`→「系统公共市场」·`user`→「个人账户」（两种报告内容性质不同·不可无标混显）；③ zod：`report_dates` 三键 nullish、`scope` 枚举 nullish（旧报告无此键）。
- **回填去处**：`FRONTEND-MASTER.md` 新条目；ACTION→CLOSED 待前端接入（后端待 ff+真核）。

### FE-HANDOFF-050 〔PERF〕Ops 页按区块懒挂载：停止 8 区块 15 GET 齐发

- 状态：**CLOSED**（2026-07-16·前端已接：LazyMount 8 区块视口挂载·audit 契约形变 zod nullish+.catch 容错·「刷新审计」接异步轮询·合 `b5f4375`·前端回执）（原 2026-07-16·OPS-PERF 真库诊断）
- **前端受理（2026-07-16 · 架构师拆车）**：登 `FRONTEND-MASTER.md` `FE-CONSUME-050`,拆两段——**050-A**(①区块懒挂载 + 锚点协调 + ③独立骨架·前端自足);**050-B**(strategy `audit` 契约形变接入 + 刷新按钮走 `POST coverage-snapshot/async`)。
- **契约补段已消费(2026-07-16)**：后端已把 strategy `audit` 改读现成 coverage snapshot(27.63s→23.8ms)、新增 `audit_available`/`audit_source`/`audit_generated_at`/`refresh_hint`——**050-B 后端端点已 ready**(不再是等后端),前端 zod 破坏性跟改(`dataSyncStrategySchema` 显式接 audit 新形 + 四新键 nullish)+ OpsSync 渲 audit snapshot/空态刷新按钮,已转前端接入。**达标口径边界**:strategy 27.6s 后端已消除;050-A 懒挂载达标 = 首屏 GET 15→少数,**不治 health 自身 dashboard ~7s**(后端 dashboard 缓存另车)。
- **实测**：打开 `/ops` 一次挂载全部 8 个区块、齐发约 15 个 GET（`OpsPage.tsx:37`），其中 `strategy` 27.6s、dashboard 冷缓存 ~7s——页面首屏被最慢请求拖死。后端在修查询本身，但**首屏不该发全部请求**。
- **前端需做**：① 区块懒挂载——首屏只加载系统健康（最快且最常看），其余区块进入视口/切 tab 时才发请求；② `strategy` 区块改为手动触发（后端将把精确审计改异步 task，前端配「刷新审计」按钮 + pending 态）；③ 各区块独立 loading/error 态（一个慢区块不阻塞整页）。
- **契约形变（2026-07-16 后端已落·zod 须改）**：`GET /admin/data-sync/strategy` 的 `audit` 字段**形状已换**为 coverage snapshot（原精确审计形不再返回），新增 `audit_available: boolean`、`audit_source`、`audit_generated_at`、`refresh_hint`；`audit` 可 null（无 snapshot 时）——渲「暂无审计快照·点击刷新」+ 按 `refresh_hint` 调 `POST /admin/data-sync/coverage-snapshot/async`。详见 CONTRACT-FINAL 变更登记 2026-07-16 行。
- **回填去处**：`FRONTEND-MASTER.md` 新条目；ACTION→CLOSED 待前端接入。

### FE-HANDOFF-051 〔CONTRACT·并发冲突〕异步任务跨时间槽 single-flight：同参复用 / 异参 409

- 状态：**CLOSED**（2026-07-16 开 · 前端接入 `7b0f3dd` + DEDUPE `4a47625` · 真核 a/b/c 全 PASS：同参连点仅一 POST / 异参 409 提示+续轮询 / 三面零重发）
- **前端回执（2026-07-16 · `7b0f3dd` + DEDUPE `4a47625`；真核 PASS）**：统一 409 映射(`parseAsyncTaskConflict` 只认 K-8 形·未知 409 走原错误态)+`existing_task_id` 提取续轮询 + 复用态直取 `task.id` 零重发(可续 409 转缓存成功态·结构性防 remount 重发)+4xx 全不重试；触发面 Ops 同步/审计、bench、shadow、stock-analysis 全接。同参连点单 POST、异参 409 接续与 remount 零重发三门均已真核，本项全 CLOSED。
- **影响面**：首批新闻三类、market incremental、两条全局 pipeline、单股 factor snapshot / stock analysis 异步入口。成功响应 shape 不变；同 canonical 参数撞活跃任务时后端复用既有 task 且不重派。
- **新增错误态**：同一 concurrency resource 已有 `queued/running` 任务、但本次 canonical 参数不同 → `409 {"detail":"task already running with different parameters: <task_type> existing_task_id=<id>"}`。这是已有任务占用，不是 provider/网络失败。
- **前端需做**：① 409 不做自动重试，提示「同一资源已有任务运行中」；② 可从 `detail` 中展示/提取 `existing_task_id` 并继续走既有 `GET /tasks/{id}` 轮询；③ 成功复用时直接使用响应内 `task.id`，不要因 `dispatch=null` 再发一次 POST。其他 4xx/5xx 处理不变。
- **回填去处**：相关触发按钮/任务轮询统一错误映射；ACTION→CLOSED 待前端接入验证。

---

### FE-HANDOFF-055B · readiness scan items 改摘要投影(DP-P0-1 二次回炉·体积门)

- 状态:**ACTION**(2026-07-17·DP-A 方案 B 三次回炉契约先行；原摘要形已受理，本次新增 pending 语义与二次瘦身)
- **前端受理(2026-07-17·架构师)**:并入乙微车(fe-f4-wf-consistency 一车)——①zod:items 换摘要形(`blocking_keys/warning_keys/recommended_action_keys` 键列表+计数·data_quality 只留 summary),★旧全文字段删声明防 parseStrict 炸(readiness 走 parseStrict·必填残留=后端 ff 后整包炸);②UI:LabReadiness 「blocking[0].reason」列改渲键名(键→中文词表映射·未知键原样);③repair 响应形同步核;④nullish 兼容新旧(后端待 ff 期间不炸)。真核=后端 ff 后列表照渲+体积 <100KB。
- **变了什么**:`GET /analytics/report-readiness/scan` 的 `items[]` 每股改摘要形(键见 CONTRACT-FINAL 行·blocking/warnings 变键列表+计数·data_quality 只留 summary)——200 股 812KB→预期 <100KB;顶层 `summary`/`repaired` 不变。
- **前端行动**:列表页改读摘要键(`blocking_keys/warning_keys/recommended_action_keys`);需要完整明细的股走单股 detail 端点(零变)。
- **三次回炉追加语义**：GET 不再逐股实时算因子，改读现成因子文档；文档 miss/结构不完整时行返 `status:"pending"`、`score:null`、`grade:"PENDING"`、`can_generate:false`。这是“快照生成中”，不是数据 FAIL/阻塞，不自动触发 repair。
- **★前端必改**：当前 zod 已接受 pending，但 `LabReadiness` 仍只按 `can_generate` 分支。必须优先判断 `row.status === "pending"` 并显示「因子快照生成中」，禁显示「可生成」或「0 项阻塞 · 0 项警告」；pending 行禁用修复按钮，按既有轮询策略重查。
- **二次瘦身**：scan item 不再返回 `generated_at` 与嵌套 `summary`；两字段当前 zod 已 nullish，可直接兼容。`data_quality_summary`、键列表/计数、顶层 `summary/repaired` 保留。
- 回填:真核过后本条翻 CLOSED。

### FE-HANDOFF-054 · coverage-snapshot GET 转 peek-only(OPS-PERF 孪生修·空态原同步 45s)

- **前端受理(2026-07-17·架构师)**:并入 `FE-050-FIX`(乙·在途)——①空态形 `{snapshot:null, refresh_hint}` zod 接(nullish 兼容新旧·后端待 ff 期间不炸);空态渲「暂无快照·点击刷新」走既有 POST async+轮询(hint 对上现成 `useRefreshCoverageSnapshot`);②GET force_refresh 前端无消费面(核实·零改);③有快照 shape 零变。连同 useDataSync 拆两独立 query 一车交付;真核=后端 ff 后 050 刷新链全链复验。

- 状态:**OPEN**(2026-07-17·后端已落·按新钉纪律:本条+契约行先行转发前端·之后才 ff;053 号在 readiness 车[待 ff]·本条错号不改防撞)
- **变了什么**:`GET /admin/data-sync/coverage-snapshot` ①空态不再同步算 45s——返 `{snapshot:null, refresh_hint:"POST /admin/data-sync/coverage-snapshot/async"}`(<100ms);②`force_refresh=true` 语义改「请求刷新非等待刷新」=转发异步任务返 task id(TaskRunEnqueueResponse 形·非同步等实体)。有快照时响应 shape 零变。
- **前端行动**:①空态按 `refresh_hint` 触发异步刷新+轮询(BE-017 修后异步链已通);②若有消费 `force_refresh=true` 的面,改接 task 形(或直接改用 POST async 端点)。
- 回填:真核过后本条翻 CLOSED。

### FE-HANDOFF-052 〔CONTRACT·账户核算〕成交拒绝态与现金流水真实分列

- 状态：**ACTION**（2026-07-17·ACCOUNT-CONSERVATION 后端车；终态见 `CONTRACT-FINAL` K-9）
- **成交写入**：`POST /investment-accounts/{account_id}/trades` 的 `amount` 缺省由后端按 `price*quantity` 派生；负数或超默认 0.5% 容差返回 422。卖出量超过可卖量整笔 422，`detail.available_quantity` 可用于前端提示，不得把失败当成功或本地钳位后重发。
- **新增结构化 422**：超卖 `detail.code=INSUFFICIENT_AVAILABLE_QUANTITY`，带 `requested_quantity/available_quantity`；金额超差 `detail.code=TRADE_AMOUNT_MISMATCH`，带 `amount/expected_amount/tolerance_ratio`。前端展示后保留用户输入供修正。
- **组合概览**：`GET /analytics/portfolio/overview.cash_flow_summary` 的 `by_type` 现为人工流水真实 canonical 聚合；`inflow/outflow/net` 仅解释人工流水，新增 `manual_cash_balance/trade_cash_delta/current_cash`。交易现金已在 `current_cash` 内，前端不得重复扣加；中文/英文流水类型映射后同义（`出金 -100` 与 `WITHDRAWAL 100` 均贡献 `-100`）。
- **前端动作**：zod 增量声明上述 summary 字段与结构化 422；若现有 UI 把 `net` 当当前现金，改读 `current_cash`；`by_type` 按 canonical 枚举映射中文标签。

---

### FE-HANDOFF-055 〔CONTRACT·输入收紧〕交易日志持久化复盘必须绑定账户

- 状态：**ACTION→CLOSED 待真核**（2026-07-17 开 · 同日前端接入 `2462ee0`）
- **前端回执（2026-07-17 · `2462ee0`）**：上传流强制选账户(Select 必选+提交 gate)+显式 `persist_reviews:true`+`account_id`;422 不重试、toast「请选择复盘账户后重试,所选文件已保留」(文件/筛选状态保留);413 沿用;body 过 zod 校验(空 body 径无残留·唯一调用点全参);临时分析 false 径=产品无需求未做(契约条件项)。真核 ⏳ 候后端实现 ff:上传→异步任务→账户复盘全链+422 保留状态。
- **影响端点**：`POST /trade-journal/analyze`。`persist_reviews` 缺省为 `true`；为 `true` 时请求必须带当前用户拥有的 `account_id`，缺失固定返回 `422 {"detail":"account_id is required when persist_reviews is true"}`。成功响应仍为既有异步 `{task, dispatch}` shape。
- **为什么收紧**：复盘最终写入 `account_trade_reviews.account_id NOT NULL`；此前无账户请求会先建 `import_batches/raw_import_records`，再在复盘写口撞 NOT NULL，留下半成品。后端现将批次、原始行、复盘收进单事务，并在创建任务前拒绝无账户持久化请求。
- **前端行动**：① 发起“保存复盘”的分析时必须把当前选中账户 `account_id` 一并提交；无已选账户时禁用提交并提示先选账户。② 若产品只需临时分析且明确不落复盘，显式传 `persist_reviews:false`，此时可不传账户；UI 不得声称已保存复盘。③ 422 属用户输入问题，不自动重试；保留上传/筛选状态供用户选择账户后重提。④ 上传超限 413 处理不变。
- **回填去处**：Decision/交易复盘上传入口与请求类型；前端接入回执后本条 ACTION→CLOSED。

---

### BE-HANDOFF-036 〔NOTICE·决策计划语义加固〕累计成交字段与确认 fail-closed

- 状态：**CLOSED（BACKEND + FRONTEND）**（2026-07-20；K-23 后端迁移 108、状态机、累计成交与 confirm 已真核；前端 FE-AUDIT-015A `f360251` 及合批真核 A1/A2 PASS）。
- `GET /trade-plans`、`GET /trade-plans/{id}` 与 link-trade 成功响应仅 additive 增 `filled_shares/fill_count/simulated_pnl/simulated_return_ratio`；既有 status 枚举不新增，部分成交继续 `QUEUED`，累计达计划量才 `FILLED`，`linked_trade_id` 仍表示最新成交。
- `POST /trade-plans/{id}/confirm` envelope 与 `verdict:"ok|warn|block"` 不变；`checks[]` 可新增 `account_capacity`。可交易性未知/涨跌停方向 gate 不通过、现金未知或不足、T+1 可卖量未知或不足均改为 `block`，不再 fail-open 或静默钳位。
- 前端 checks 通用数组与 additive 列表解析本身兼容，但 FE-FUNC-AUDIT-014 已证实两处承重偏差：link-trade 对合法 `QUEUED` 仍固定提示 `FILLED`，且 DecisionCard 未按 K-23 状态矩阵裁动作。由 FE-AUDIT-015A strict parse link 响应、按 `QUEUED|FILLED` 分提示，并以共享能力 helper + hook 守卫实现 DRAFT finalize、ACTIVE/QUEUED link、终态只读；不得自行制造 `FILLED`。
- 前端终态：真实 `40→重复40→60` 得 `QUEUED/40/1→QUEUED/40/1→FILLED/100/2`，提示、DB 与失效次数一致；DRAFT/ACTIVE/QUEUED/FILLED/EXPIRED/ABANDONED 六态动作矩阵、非法状态写 0 请求、confirm `execute:false` 均通过。证据归 `staging-verification-台账.md` 的 FE-AUDIT-015 合批段。

---

### BE-HANDOFF-037 〔NOTICE·影子账户指标可比性〕不可比 delta 置空

- 状态：**BACKEND CLOSED / NO FRONTEND TASK**（2026-07-20；K-26 合批真核 PASS）。
- `actual_vs_shadow.total_return|sharpe|win_rate` 继续保留 `actual/shadow/delta`；每项 additive 可增 `comparable/reason/actual_basis/shadow_basis`。实际收益率/Sharpe 与影子回测当前基数不同，后端不再直接相减，故前两项 `delta=null`；win_rate 只有同为扣费后闭合交易且 universe 可比时才给 delta。
- 前端本批不抢跑消费；现有 zod 若允许 nullable/additive 可零改继续工作。后续展示消费时，`delta=null` 必显示短横线或“口径不可比”，不得按 0 展示或用颜色暗示持平；可选显示 reason/basis。POST/GET 顶层 envelope、任务与属主语义不变。

---

### FE-HANDOFF-056 〔CONTRACT·单位口径〕资金流统一元、AUM 缺失诚实降级、Zoo unit-fix 版本跳变

- 状态：**ACTION→CLOSED 待分期真核**（2026-07-17 开 · 同日前端接入 `1899fb6`）
- **前端回执（2026-07-17 · `1899fb6`）**:①资金流零换算确认(FundTab 唯一消费点·grep 零残留·kind=large 自动进档);②rebalance 降级两键 additive+「数据降级」条+★空 TCA 显式占位(原 `length>0?卡:null` 静默隐藏已拆);③provenance 徽标严格 `===v2_unitfix` 才渲+不可比文案+无拼接面备档。真核分期:Phase 2 回填完验元量级真渲/Phase 3 重算验 provenance+AUM 降级真库。
- **资金流**：`GET /quote/fund-flow/{ts_code}` 的明细、latest、汇总金额统一为 **CNY 元**；Tushare `moneyflow` 从万元在入库边界转元。shape/字段名不变，前端金额格式化必须按元输入，不得再乘 `10000`；切换时后端会原子回填存量，禁止混态窗口。
- **rebalance**：`GET /analytics/portfolio/rebalance` additive 增 `degraded:boolean`、`degrade_reasons:string[]`。AUM 缺失时 `degraded=true`，原因固定含「AUM 不可得」，TCA/容量不造值；前端须在调仓建议旁显降级提示，不能把空 TCA 显示为“成本为 0”或隐藏原因。
- **Zoo provenance**：43 个受 VWAP 单位修复影响的因子重算后 `query_version=alpha_zoo_v2_unitfix`。前端如展示/缓存 Lab 验证结果，须显 provenance：**“v2_unitfix：修正 amount/vol 单位口径；历史 v2 值口径不同，不可直接对比”**；版本切换时清理或分隔旧缓存，不拼成连续序列。
- **前端动作**：zod additive 声明 rebalance 两字段并渲染降级；核全部 `/quote/fund-flow` 消费面没有额外万元→元换算；Lab 因子版本处显示上述 provenance。后端 Phase 1 合并后资金流新写为元，Phase 2 真库回填完成才开放读取切换；Zoo 文案随 Phase 3 重算启用。
- **前端受理(2026-07-17·架构师·派甲 FE-CONSUME-056)**:①资金流消费面已核**零换算**(FundTab/schema 无 ×10000/万元字样·直渲后端值)——切元零改,顺核金额列量级显示(元后数字大·§2.5 量级类可万/亿缩写);②rebalance zod additive `degraded/degrade_reasons`(nullish 兼容)+ 调仓建议旁降级提示(「AUM 不可得·TCA/容量不可算」·禁把空 TCA 显成本 0);③Lab 验证结果处显 provenance(`query_version` 已在 schema·加「v2_unitfix:修正 amount/vol 单位口径·历史 v2 不可直接对比」文案·版本异构时不拼连续序列)。真核候 Phase 2/3 分期。

- **★⑪ Zoo 重算实测收口(2026-07-17·Codex-DB·Phase 3 真库跑完)——榜单方向级洗牌,前端因子榜必刷**:
  - **范围修正**:受 VWAP 单位修复影响的因子实测为 **78 个**(Alpha101 43 + GTJA191 35),非早前估的 43;全量以 `alpha_zoo_v2_unitfix` 重跑,77 成功 + `alpha101_097` 保持 unsupported(零行·`available=false`);`GET /quant/factors` 投影 **78/78**·`ic_available=77`·`query_version=alpha_zoo_v2_unitfix`。**shape/字段名零变**(不是契约变更,是数据实质变更)。
  - **为何前端必须刷(不是可选)**:同一 07-15 窗口纯计算对拍(已排两天行情漂移)——**77 因子里 60 个 IC 变、11 个 RankIC 符号翻转**(如 `gtja191_012` −0.023→+0.033、`alpha101_057` −0.040→+0.015、`gtja191_154` +0.016→−0.019)。**这不是数值微调,是因子有效性的方向反转**——旧榜单里涉 VWAP 因子的「有效/无效、正向/反向」判断南辕北辙,原样展示 = 给用户看错的排名结论。
  - **前端动作**:(a) 因子榜/Lab 验证若有**缓存/快照/version pin**,按 `query_version` 失效旧值——旧 `v2`(非 unitfix)一律不可与新值同列或拼连续序列;(b) 因子榜相关 **Ladle story + Playwright 视觉快照基线作废重拍**(排名顺序已变,旧基线必红);(c) 榜单展示处挂 §③ provenance 文案。
  - **新榜单锚(供前端核对/占位·完整日 2026-07-17·20 日前瞻)**:Top `gtja191_016`(RankIC 0.0482·正 IC 率 75.78%)/`alpha101_050`/`alpha101_032`;Bottom `gtja191_138`(−0.0634)/`gtja191_179`(−0.0503)/`alpha101_078`(−0.0478)。证据 `/tmp/unit_vwap78_final_20260717.json`(架构师台账 `architect-裁定日志-202607.md` ⑪ 段已落)。

---

### BE-HANDOFF-038 〔SECURITY·公开投影〕公告洞察 `metrics` 默认拒绝内部解析字段

- 状态：**CLOSED·K-29 038-A1/A2 真核 PASS**（公开 allowlist、Network 零 marker、内部 raw 保留及单查询均通过；来源 FE-FUNC-AUDIT-016 P1-3）。
- 当前 `GET /analytics/stocks/{ts_code}/announcement-insights` 经 `list_announcement_insights_pg()` 使用 `SELECT *`，数据库 `metrics` 又混放 `pdf_path/parse_error/parser/pdf_url/warnings/evidence_snippets/score_reasons` 等内部解析数据；普通 Symbol 用户可在响应中取得本机路径或原始异常。前端修前还把未知 scalar 放进“技术详情”，但即使删 DOM，浏览器 Network 泄漏仍在。
- 后端最小修法：为公开端点建立显式 row/projector/response model，顶层和 `metrics` 均正向 allowlist；保留既有公告业务字段、业务指标及明确安全的解析状态/页数，剥离路径、原始异常、parser 内脏、warnings/score/evidence 调试载荷与未知键。内部表/日志继续保留诊断，不改入库 schema；安全修复允许删除不应公开字段，但须先由后端架构师在 `CONTRACT-FINAL` 下一正确性批锁定公开字段终态。
- 门：单测注入绝对路径、traceback、DSN/SQL/token/secret、嵌套未知键，列表/单行真实 HTTP 响应与序列化 JSON 零 marker，合法标题/日期/risk/key_points/业务指标/安全状态不丢；属主/权限与查询次数不变，无 N+1。真核用 disposable/受控数据或生产只读抽样，不写真业务行。

---

### BE-HANDOFF-039 〔SECURITY·错误投影〕非 TaskRun 公开异常默认拒绝

- 状态：**R3 REQUIRED**（B3 point/error 全门 PASS；B1 公开投影 PASS，唯一剩余为同 idempotency queued TaskRun 复用时 broker 二次派发；不重开 B3、K-27、盘前或 038）。
- 当前可达链至少包括：`POST /trade-journal/analyze` dispatch 503 的 `detail=f"task dispatch failed: {exc}"`；盘前 `sector_digests_meta.degrade_reasons[].reason` 的 provider/LLM `str(exc)`；`GET /quote/fund-flow/{ts_code}` 的 `error` 原始 provider 异常。前端 017B 会只显状态派生摘要/reference，但 Network 仍不应携带路径、栈、凭据或供应商原文。
- 后端最小修法：复用集中错误基座，为上述非 TaskRun 路径记录内部 raw + 严格 reference，公开 shape 保持现有 string 字段兼容但值改为固定安全类别/中文摘要，可附合法 `TASK-ERR-[A-F0-9]{32}` reference；禁止从异常正文采信伪 reference。413/422 等用户输入错误保留可行动的结构化语义，未知异常默认拒绝；不得把 succeeded 业务结果、K-27 TaskRun 投影或全仓所有 `str(exc)` 无边界混入同一车。
- 门：受控 503/200 provider/degrade 异常覆盖 path/traceback/DSN/SQL/token/secret/伪 reference，原始 Network/响应 marker=0、内部日志可按唯一 reference 定位；合法 409/413/422、timeout/Abort、真无数据/降级状态语义不退化。零新增查询/轮询，字符串投影有长度/深度护栏。真核无需生产业务写。
- R2 终态：`POST /trade-journal/analyze` 成功 envelope 的 `task` 必复用现有 TaskRun 公共 projector，公开 `payload=null` 且剥离四个租约/fencing 字段，内部 task 不变；fund-flow 对 realtime/cached/historical 的 point 建正向 allowlist，`points/latest/summary.latest/top_*` 均只能来自投影副本，禁止 `raw`、存储列或未知 provider 字段穿透。保持 envelope、dispatch、合法零/NULL、顺序/聚合、错误 reference 和调用次数。K-29 R2 PASS 前 `BE-HANDOFF-025/029` 继续冻结。
- R2-R1 补门：上游 helper 以返回值携带非空 `error` 时，公开只能给固定资金流 source 文案；该普通字符串没有可信 provenance，不附伪 reference。内部日志保留原文，完整 HTTP JSON 对路径、DSN、SQL、凭据和 provider 原文零命中。
- R3 终态：trade-journal 只允许 `task_run_should_dispatch(task)` 为真时入 broker；首次创建恰一派发，同 idempotency/active queued 或 running 复用零再派，只有 `DISPATCH_FAILED` 的安全 CAS 恢复可重新成为 created 并恰一重派。TaskRun id、公开投影和既有失败恢复语义保持。
