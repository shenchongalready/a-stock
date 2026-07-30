# Backend 当前架构

本文描述 A-stock Backend 当前模块、数据流、Owner 和生命周期，不记录任务流水或演进时间线。强制工程规则见 [CODE-STANDARDS.md](CODE-STANDARDS.md)，公开契约见 [CONTRACT-FINAL.md](CONTRACT-FINAL.md)，未完成事项见 [TASKS.md](TASKS.md)。

## 1. 系统边界

Backend 是独立 FastAPI 服务，负责 HTTP API、领域计算、异步任务、数据同步和 PostgreSQL/TimescaleDB 持久化。仓库不包含前端业务源码、生产部署控制权或真实下单能力。

```text
HTTP client
  → FastAPI middleware / src/api
  → src/services
  → src/repositories + src/infrastructure
  → PostgreSQL / TimescaleDB

scheduler
  → Dramatiq broker
  → six worker queues
  → task handler
  → domain service
  → durable result / TaskRun

external provider
  → shared bounded client
  → domain normalization
  → PIT/versioned facts
  → API or asynchronous derived result
```

## 2. 分层与依赖方向

| 层 | 路径 | 职责 | 不得承担 |
| --- | --- | --- | --- |
| API | `src/api/` | 路由、鉴权入口、请求/响应模型、HTTP 错误投影 | 领域计算、逐行查询、外部连接管理 |
| Service | `src/services/` | 用例编排、事务边界、状态机、领域规则 | 重复基础设施样板、第二套契约真相 |
| Repository | `src/repositories/` | SQLAlchemy Core/原生 SQL、属主/PIT/范围过滤、批量读写 | HTTP 语义、跨域业务决策 |
| Infrastructure | `src/infrastructure/` | 数据库、Redis、对象存储、HTTP、LLM、schema parity 等基座 | 业务策略和用户态降级文案 |
| Quant | `src/quant/` | 因子、风险、归因、回测、组合优化与 TCA 纯计算 | 数据拉取、用户权限、持久化事务 |
| Workflow | `src/workflows/` | 跨服务的长链编排和阶段化结果 | 绕过 TaskRun、lease 或 fencing |

依赖原则是外层调用内层：API 调 Service，Service 调 Repository/Infrastructure/Quant。公共解析与安全原语位于 `src/utils/` 或明确基础设施 owner，禁止在领域服务复制。

## 3. HTTP 与契约

- FastAPI 应用与路由位于 `src/api/`；公开字段和兼容语义由 `CONTRACT-FINAL.md` 唯一裁定。
- 运行时 OpenAPI 与 `contracts/api-route-manifest.json` 提供机器可校验的路由和 schema 身份；`API-ENDPOINT-GUIDE.md` 只解释端点用途。
- 鉴权和属主检查必须先于 body、文件、对象、Provider 与昂贵 SQL。
- 同步读面不得隐式 enqueue、写库或触发重计算；需要刷新时使用明确写入口与 TaskRun。
- 大响应、上传和下载走有界流式路径，并在断连、取消和异常时关闭底层资源。

## 4. 数据与迁移

- PostgreSQL 是业务事实层；TimescaleDB 承载行情、因子、风险、健康历史等时序事实。
- `src/infrastructure/schema.py` 维护 disposable 初始化所需的 schema parity；Alembic 是版本迁移链。当前仓库迁移链唯一末端为 `20260725_115`。
- Repository 查询先做 user/account 属主、状态、PIT 和日期边界，再排序、限行或聚合；批量接口不得形成 N+1。
- 财务事实使用 `ann_date <= as_of`，行情/因子/回测统一前复权并显式携带时间与版本。
- 新索引、统计、downgrade、concurrent DDL 和 schema verification 的硬门统一由 `CODE-STANDARDS.md` 定义。
- Backend RealDB Verifier 只在本地、disposable 或明确隔离的非生产数据库验证；生产迁移属于 Deploy/CUTOVER 发布链。

## 5. Worker、scheduler 与 TaskRun

固定 Dramatiq 队列为：

- `interactive`
- `alert`
- `ingest`
- `llm`
- `backfill`
- `default`

actor 映射与执行策略位于 worker/task policy 模块并由测试钉住。scheduler 使用 standalone 或 embedded 二选一和唯一 owner 锁；重复派发由 canonical identity、幂等键和 TaskRun 状态抑制。

TaskRun 是异步执行的持久化生命周期记录。enqueue 只表示消息受理；最终成功必须同时证明 worker 处理、业务结果发布和 API 可读。lease、generation、owner token 与条件更新阻止 stale worker 发布。

## 6. 领域模块

### 6.1 市场、基本面与 Provider

`src/services/market/`、`fundamental/`、`providers/` 和数据同步服务负责外部事实获取、规范化、版本与覆盖状态。HTTP Provider 统一使用共享有界客户端；Redis 冷却和 circuit 只做协调，不成为事实真相。

### 6.2 新闻、事件与报告

`src/services/news/`、`event/`、`event_query/`、`report/` 与对应 repositories 维护新闻、事件、实体/主题关系、报告和对象资产。新闻搜索当前继续使用既有公开四臂语义；专用读模型仍为 deferred，不得用旧慢查询永久 fallback。

### 6.3 研究、因子与组合

`src/quant/`、`src/services/factor/`、`portfolio/` 和 `research_portfolio/` 负责 PIT 因子、风险、回测、归因、组合优化与 TCA。算法层只消费显式输入，不自行访问用户数据或外部 Provider。缺数据、待校准和不可交易状态必须诚实返回。

### 6.4 账户与核算

`src/services/account/` 与账户 repositories 负责账户、成交、持仓、现金、复盘和估值。成交、持仓、已实现盈亏和现金共享同一核算语义；属主门、幂等键和事务保证跨用户隔离及重放安全。系统只提供研究和建议，不下真实订单。

### 6.5 运维读面

`src/services/ops/` 与管理路由提供健康、覆盖、审计、修复和有限的管理员入口。读面与修复入口分离；管理员权限不等于生产部署或数据库凭据。

## 7. 派生数据与 last-good

派生读面必须有明确 owner、input version、freshness/coverage、current pointer 和失败语义。缓存只加速可重建结果，不能替代持久化真相。

Attribution Snapshot Phase A 使用 immutable versions、mutable current state、attempt ledger、input generation 和 dirty guard。它当前只支持内部/admin shadow；普通用户公开切换仍处于 HOLD。

任何 generation 构建或增量追平失败都保留 last-good，不得把半成品设为 current；旧 owner、脏 input 或计算前后版本变化时禁止发布。

## 8. 外部资源与安全

- Redis cache、broker、MinIO/S3、LLM 和数据 Provider 都有独立 connect/read/pool/total budget。
- 上传、对象读取、PDF/CSV 解析、线程/进程、连接池和响应大小都有资源上限。
- 外部原始异常只进入受控内部日志；公开响应使用固定安全文案或安全 error reference。
- Token、密码、连接串、私有路径和敏感 payload 不得进入公开响应、TaskRun 投影、日志制品或 Git。

## 9. 验证与发布交接

1. Developer 在任务分支提供静态、单元和契约证据。
2. Backend Architect 对 exact SHA Review；作者和 Bot 不得自审。
3. Review 后通过受控 `integrate-ff` 进入 Backend `master`。
4. 需要数据库验证时，Backend RealDB Verifier 只对已进入 `master` 的 exact SHA 和非生产数据库取证。
5. Backend publish 产生不可变 amd64 镜像、Alembic head、契约与 schema verification 身份。
6. Deploy 发布链独立核 release eligibility、备份、生产迁移、Runtime/RealDB、观察和回滚。

任一步的 SHA、digest、迁移 head、契约或数据水位漂移，受影响的旧证据立即失效。
