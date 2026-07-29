# Backend 工程与文档规范

本文件是 A-stock Backend 仓的唯一工程规范入口，适用于后端规格、实现、Review、真库验证与发布交接。角色权限仍由 `AGENTS.md` 和 `agents/` 定义，任务范围仍由本仓 Issue 定义。

本规范继承 [A-stock 共同工程规范（固定版本）](https://git.a-stock.cc/a-stock/a-stock-deploy/src/commit/b46e1f45494d56b274041a1c6f0d99656fdb605f/docs/CODE-STANDARDS.md)。Backend 可以增加更严格的领域门禁，但不得弱化共同规范中的身份、安全、证据、发布、文档、数据真实性、PIT 或前复权边界；发生冲突时立即停止并交由架构裁定。

## 1. 继承、规范词与真相层级

- “必须”“禁止”“不得”是失败关闭的硬门；无法证明满足即不得合入或发布。
- 真相层级依次为：本仓权威 Issue、公开契约与 schema、实现和锁文件、绑定 exact SHA 的测试与真核证据。临时脚本、缓存、日志摘要和口头说明不得成为平行真相。
- 规格、实现、Review、真库与运行态证据必须绑定精确输入身份；HEAD、数据水位、迁移 head、镜像 digest 或契约身份变化后，旧结论不得直接复用。
- 每个业务事实只能有一个 owner、一个规范计算位置和一个权威状态来源；派生读面必须可追溯、可重建并诚实标注版本与新鲜度。

## 2. 开工前设计门

- Issue 必须先定义目标、非目标、允许路径、公开契约、数据不变量、失败语义、资源预算、迁移与运行态影响、验证、teardown 和回滚。
- 设计须从完整链路与所有调用方出发，检查同步 API、异步任务、批处理、管理员入口、定时任务和发布交接，不得只根据当前文件局部修补。
- 同一根因第二次 Review 或真核失败时进入 DESIGN RESET：停止连续补丁，重新列出承重假设、候选方案、反例、成本归属和可证伪准入门。
- 任何新增表、字段、状态、缓存或包装层都必须有明确 owner、写入方、读取方、生命周期和删除条件；不能证明必要性时不新增。

## 3. Python、SQL 与 API 契约

- Python 版本与第三方依赖由 `pyproject.toml` 和 `uv.lock` 锁定；开发、CI 与生产镜像使用同一锁，不依赖本机路径、环境遗留或安装顺序。
- 公共边界使用明确类型和封闭响应模型；公共解析、日期、数值、clamp 与标识符校验复用公共原语，不在服务内复制私有 helper。
- SQL 使用 SQLAlchemy Core 或仓库统一查询 helper，值参数必须绑定；动态表名、列名、排序键只允许经过封闭白名单。
- 查询在数据库侧先做属主、PIT、状态和范围过滤，再排序、限行与聚合。禁止应用层 N+1、逐行 DB/HTTP、无界扫描、先取全量再过滤及重复读取同一事实。
- 事务边界必须显式；不得复制 `session_scope`、连接管理、提交或回滚样板，不得让同步阻塞 I/O 占用事件循环。
- 公开 HTTP 契约默认只做 additive 变化；旧字段、默认行为、顺序、合法 `0`/`null` 和错误信封保持。需要破坏性变化时必须先修改权威契约并完成消费者迁移与版本裁定。
- 鉴权与属主校验须在 body、对象、昂贵 DB/Provider 读取之前完成；不存在与非属主保持同形，不泄露路径、SQL、DSN、凭据、内部 token 或 traceback。

## 4. 数据真实性、PIT 与前复权

- 所有历史、验证、建议、回测与影子账户计算必须按 PIT 读取；请求和结果显式携带适用的 `as_of`、`effective_time`、交易日与数据版本。
- 财务数据只有在 `ann_date <= as_of` 时可见；同报告期存在多版本时选择该时点已经公开且有效的历史版本，不得使用后来修订值回填过去。
- 因子、有效性验证、投资建议、回测和影子账户统一使用前复权价格与收益。禁止混用 `close`、不同复权口径或用未来 corporate action 影响历史结果。
- 外部或派生数据必须保留 source、query/methodology version、`data_as_of`/`generated_at`、coverage 与完整性证据；来源冲突时按已声明规则处理，不得静默猜值。
- 缺失、过期、部分成功和降级必须分别投影为 `partial`、`stale`、`degraded` 或 `unavailable` 等明确状态。合法零保持零，缺失保持 `null`，禁止用默认值、缓存或合成数据伪装完整结果。
- 建模或校准证据不足时只允许标记待校准或不可用；不得把合成压力、回测、缓存命中或 schema 存在冒充真实业务能力。

## 5. 状态写入与任务生命周期

- 业务写入必须有稳定幂等键、唯一约束或条件更新；重试、并发和消息重放不得重复落库、重复扣费或重复产生外部副作用。
- 多步链路优先同事务完成；无法同事务时必须提供可重入状态机、补偿、fencing、lease、generation 与对账，不得留下半成品。
- 状态转换使用数据库条件更新或锁证明唯一 owner；旧 owner、过期 lease 和错误 generation 不得发布结果或释放新 owner。
- TaskRun、outbox、业务结果和 current pointer 的发布顺序必须原子或可证明恢复；failed、cancelled、deadline、lease-lost 和 dispatch-failed 不得覆盖 last-good。
- 必须定义僵尸识别、恢复、重试上限、死信或人工处置及安全错误引用；恢复不能创建第二个逻辑任务或第二次副作用。
- teardown 只删除本任务唯一 marker 及其全部派生物，前后对账行数、状态、checksum、连接与临时资源；禁止按宽泛业务条件清理。

### Dramatiq 六队列与 scheduler

- Dramatiq 队列固定为 `interactive`、`alert`、`ingest`、`llm`、`backfill`、`default` 六类；每个 actor 到队列的映射必须显式声明并由测试钉住，禁止依赖隐式默认值漂移。
- scheduler 必须在 embedded 与 standalone 中二选一；生产不得同时启用两种模式，也不得在未持有唯一 owner 锁时派发。
- scheduler 必须证明唯一 owner、锁与心跳有效，并对 misfire、漏跑、owner 丢失提供有界恢复；同一 canonical/idempotency 身份的重复派发必须被抑制且不得改写既有 active task。
- worker 代码或镜像变化后，只能由获授权运行角色刷新全部六队列；Git 合入、enqueue 成功或单队列启动均不代表新实现已经生效。
- 刷新验收须逐队列核对 revision 或镜像 digest、`heartbeat=6/6`、每队列恰一实例，并逐队列执行无业务副作用 smoke；异常、残留旧 revision 或缺队列时失败关闭。
- enqueue 成功只证明消息已受理，不得冒充任务完成、业务副作用落库或结果已经可读；验收必须贯通 TaskRun、worker、持久化与最终 API 读取。

## 6. Migration、索引与统计

- Alembic 保持唯一 head；迁移同时维护 schema parity、约束、索引、读写方和对应 head 的 fail-closed schema verification 制品。
- 大表新增查询列、表达式索引或小比例回填后必须显式 `ANALYZE`，并验证 `last_analyze`、计划、row estimate、buffers、temp 和 chunk exclusion。
- `CREATE INDEX CONCURRENTLY`、可重放重试、INVALID 残留清理与后续事务 DDL 必须按 PostgreSQL 真实事务边界设计；不得用 `IF NOT EXISTS` 掩盖错误定义。
- downgrade 若会丢失合法数据，必须默认拒绝并要求显式有损确认；upgrade、downgrade、失败注入和重放均要证明 revision、事实 checksum 与对象残留符合预期。
- 开发者不得 apply 任何真库；Backend RealDB Verifier 与生产迁移的权限严格按下一稳定子章节分离。所有真核必须记录锁等待、长事务、无效索引、ANALYZE、回滚和清理。

### RealDB 与生产迁移权限边界

- Backend RealDB Verifier 只验证本地数据库、disposable 数据库或任务明确指定并隔离的非生产数据库；不得把云端生产库作为独立后端仓验收环境。
- Backend RealDB Verifier 不持有、不读取、不借用云端生产凭据，不连接生产库冒充本地 RealDB、Runtime 或发布验收。
- 生产 migration 仅由 Deploy/CUTOVER 发布链中的 SRE 或获授权运维角色执行，并使用该链的备份、schema verification、观察与回滚门。
- 首次生产切换必须另有用户明确授权；代码 Review、Backend 合入、镜像发布或非生产 RealDB PASS 均不构成该授权。
- Backend RealDB Verifier 的 PASS 只能证明绑定 exact SHA 和指定非生产数据库的门禁结果，不得表述或复用为 CUTOVER、云端生产 migration、生产 RealDB 或生产 Runtime PASS。

## 7. 依赖、资源与外部系统

- Redis、数据库、Provider、对象存储和 broker 都须有明确 connect、read、pool-wait、retry 与 total budget；预算包含排队和重试，不得依赖外层 watchdog 掩盖内部无界等待。
- 连接池、线程、进程、并发槽、响应/上传大小、PDF 页数/字符数、CSV 行数和内存均须有上限；取消、异常和客户端断连必须归还槽并关闭底层资源。
- Redis 仅用于可重建缓存、协调或冷却，不得成为未持久化的业务真相；故障时的 fail-open/fail-closed 语义由 Issue 明确。
- MinIO/S3 使用流式、有界、内容寻址写入；winner、hash、size、multipart abort、读取审计和所有权必须可证明，不能覆盖不一致的既有对象。
- Provider 统一使用共享客户端、超时、circuit/half-open 和安全降级；内部日志可保留诊断，公开响应只返回固定安全文案和可审计错误引用。
- 日志、指标、TaskRun 和公开响应不得包含 Token、密码、连接串、绝对私有路径、原始敏感数据或完整外部异常。
- 系统永不下真实订单、不接入 broker 下单接口、不代客理财；任何建议保持不可执行边界和合规说明。

## 8. 简洁性与唯一真相

- “简洁”按完成同一业务语义所需的概念、状态、分支、查询、扫描、序列化和网络往返数量衡量，不按代码行数衡量。
- 禁止无业务语义包装、纯透传层、重复 DTO、平行状态机、重复缓存真相和同一公式的多个实现。
- 同一请求内复用已经取得的属主、时间锚、数据版本和批量结果；禁止重复解析、重复序列化、重复 hash、重复 DB/HTTP 或逐项查询。
- 优化必须减少全链路总成本；把 CPU、内存、I/O、锁、temp、延迟或失败风险转移到下游不算优化。
- 不允许代码高尔夫牺牲类型、可读失败语义、失败关闭、审计、测试或回滚能力。

## 9. Backend 全链路性能

- 性能边界覆盖 `API → Redis/DB/Provider → 队列 → worker → 持久化 → API 可读` 的完整链路；异步 enqueue 很快但结果迟迟不可读仍判失败。
- Issue 必须按变更影响声明端到端 P50、P95、max 和超时预算，并分解记录 API、排队、SQL、Provider、worker、持久化与最终读取耗时。
- 同时记录调用次数、SQL 数、扫描/返回行数、计划与 execution、buffers/temp、序列化 bytes、CPU、RSS、磁盘/网络 I/O、连接池与 Provider 成本。
- 性能门使用代表性数据、三个新 backend/进程和热轮；共享 Runner 数据只作 telemetry，承重结论须在规定的隔离或真实环境复核。
- 任何局部改形都必须做结果逐字段或 canonical 等价、资源上限、并发、失败恢复与 downstream 成本验证；不得用降低召回、覆盖、精度或诚实状态换取延迟。

## 10. 测试、证据与 Review

- Gate 按影响选择：文档/policy、单元/契约、集成、迁移、真库、运行态与发布门互不冒充。纯文档任务不构建应用镜像、不生成 Runtime/RealDB attestation。
- 行为变化必须有正例、边界、失败、并发和回归测试；预期值来自独立 oracle 或冻结金标，不得用被测实现生成自己的答案。
- Developer 只提供逻辑与静态证据；Architect 对 exact SHA Review；RealDB Verifier 只对已 Review 主线执行授权真核；作者、Bot 和实现者不得自审。
- Review 后 HEAD 变化、基线前移、迁移 head、依赖锁、数据水位或运行身份变化时，受影响证据必须重新执行。
- 合入、镜像、Runtime/RealDB attestation 与 release handoff 各自保持独立身份。缺失、PENDING、FAIL、过期或身份漂移必须失败关闭。

## 11. 文档、工具采用与豁免

- 本文件是 Backend 唯一工程规范；`AGENTS.md` 只做路由，角色文件只写职责、权限、流程接口和禁止项，并链接本文件，不复制规范正文。
- 任务规格、执行证据和裁定写入本仓 Issue/PR；避免新增 per-task 规范文档或在 README、角色文件建立第二份规则真相。
- Ruff、类型检查和 lint 先离线盘点当前告警、规则收益、自动修复风险与目录影响，再按小批次启用；本任务不全仓格式化业务代码。
- 新门禁先提供当前基线、正反例和逐步收紧计划。临时豁免必须记录规则、最小范围、原因、owner、失效日期、删除条件和补偿验证，到期自动失败。
- repository policy 只钉本文件唯一入口、稳定章节、角色链接和禁止重复正文，不逐字冻结说明文字；规范演进必须通过独立 Issue、exact-SHA Review 和同等强度反例。
