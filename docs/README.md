# Backend 文档入口

本目录是 A-stock Backend 当前文档的唯一入口。文档只描述现行架构、公开契约、工程规范和未完成任务；已经关闭的流水由 Git 与 Gitea 保留，不在仓库内另建归档。

## 文档唯一入口

| 文档 | 唯一职责 | Owner | 生命周期 |
| --- | --- | --- | --- |
| [TASKS.md](TASKS.md) | 未完成任务与状态 | Backend Architect | 任务创建、裁定或完成时更新 |
| [ARCHITECTURE.md](ARCHITECTURE.md) | 当前模块边界、数据流与 Owner | Backend Architect | 架构边界变化时更新 |
| [CODE-STANDARDS.md](CODE-STANDARDS.md) | Backend 唯一工程与文档规范 | Backend Architect | 独立治理 Issue 修改 |
| [API-ENDPOINT-GUIDE.md](API-ENDPOINT-GUIDE.md) | 人读端点选型，不复制字段 schema | Backend Architect | 路由职责变化时更新 |
| [CONTRACT-FINAL.md](CONTRACT-FINAL.md) | 跨端公开契约唯一真相 | Backend Architect | 契约变化先改此文件 |
| [licenses/](licenses/) | 第三方许可证和归属 | 依赖变更实施者 | 引入、升级或删除依赖时更新 |

字段级机器真相由运行时 OpenAPI、`contracts/api-route-manifest.json` 和对应 schema 共同提供。文档不得复制出第二份可漂移的字段定义。

## 模块与 Owner

| 模块 | 代码入口 | 文档入口 | 主要 Owner |
| --- | --- | --- | --- |
| API 与契约 | `src/api/`、`contracts/` | `API-ENDPOINT-GUIDE.md`、`CONTRACT-FINAL.md` | Backend Architect |
| 数据与迁移 | `src/infrastructure/`、`src/repositories/`、`alembic/` | `ARCHITECTURE.md`、`CODE-STANDARDS.md` | Backend Developers；非生产真核由 Backend RealDB Verifier |
| Worker 与 scheduler | `src/workers/`、`src/schedulers/`、`src/services/task_handler_parts/` | `ARCHITECTURE.md`、`CODE-STANDARDS.md` | Backend Developers |
| 研究与量化 | `src/quant/`、`src/services/factor/`、`src/services/portfolio/` | `ARCHITECTURE.md`、`CONTRACT-FINAL.md` | Backend Developers |
| 账户与核算 | `src/services/account/`、账户 repositories | `ARCHITECTURE.md`、`CONTRACT-FINAL.md` | Backend Developers |
| 新闻与 Provider | `src/services/news/`、`src/services/providers/` | `ARCHITECTURE.md`、`CONTRACT-FINAL.md` | Backend Developers |
| 工程治理 | `AGENTS.md`、`agents/`、`scripts/`、`.gitea/` | `CODE-STANDARDS.md`、本文件 | Backend Architect |

## 变更规则

1. 新任务先进入 Gitea Issue；只有未完成事项才进入 `TASKS.md`，完成后从该文件删除。
2. 契约变化先修改 `CONTRACT-FINAL.md`，再修改实现、OpenAPI 和 route manifest。
3. 架构变化更新 `ARCHITECTURE.md`；工程规则只更新 `CODE-STANDARDS.md`。
4. 不新增每任务 Markdown、历史归档、审计快照或并行 TODO/BUGS/MASTER 台账。
5. 角色文件只保留权限与交付接口，并链接本目录；不得复制规范正文。
6. 历史证据使用 Gitea Issue/PR、绑定 exact SHA 的 Actions 和 Git 历史，不回填到当前文档。

## 迁移说明

- 旧技术文档的有效模块现状已收敛到 `ARCHITECTURE.md`；关闭任务、版本时间线和旧路径说明未迁移。
- 旧 TODO、BUGS、ROADMAP 与跨端 handoff 台账中的仍有效公开语义已由 `TASKS.md` 或 `CONTRACT-FINAL.md` 承接；关闭记录不保留。
- Backend 本仓的 CI、构建、运行时和 release 均不消费旧契约快照；当前 Backend 交接只消费 `CONTRACT-FINAL.md`、route manifest 与 schema verification，因此本仓不再保留人工快照副本。跨仓清理必须由对应仓的独立证据证明，不能由本仓测试代替。
