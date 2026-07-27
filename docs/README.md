# 后端文档（从这里开始）

> A 股智能投研终端的后端文档入口。后端 = `src/`（FastAPI + SQLAlchemy Core 原生 SQL + PostgreSQL/TimescaleDB + Redis + Dramatiq）。
> 后端文档全部收在 `docs/backend/` 这一处，不散落别处；前端文档在 `docs/frontend/`。

## 系统全貌（一张图）

```mermaid
flowchart TD
    Client[前端 web/ · 外部调用方] -->|HTTP| MW["鉴权中间件 enforce_authentication<br/>(同步查库走 run_in_threadpool)"]
    MW --> API["api/ 路由 · 全部同步 def"]
    API --> SVC["services/ 业务逻辑 · 事务/领域规则"]
    SVC --> REPO["repositories/ 仓储"]
    SVC --> INFRA["infrastructure/ 基座"]
    REPO --> PG[("PostgreSQL / TimescaleDB<br/>唯一事实层")]
    INFRA --> REDIS[("Redis<br/>短TTL缓存/熔断/broker")]
    INFRA -->|get_shared_http_client 显式超时| EXT["外部数据源 / LLM 中转站"]
    SCHED["schedulers/ 定时"] -->|入队| Q["Dramatiq 任务队列"]
    Q --> WORK["workers/ 异步任务<br/>(打标/回测/拉取/补齐)"]
    WORK --> SVC
    QUANT["src/quant/ 量化域<br/>因子 zoo+护栏 · 回测三验证"] --> SVC
```

## 五件套：每份管什么 / 何时读

| 文档 | 作用 | 何时读 / 写 |
|---|---|---|
| **本 README** | 导航 + 系统全貌 + 「干 X 读哪」 | 第一次接触后端、找方向时 |
| [BACKEND_TECHNICAL.md](BACKEND_TECHNICAL.md) | **架构唯一真相**：分层、基础设施模块、能力域、编码约定 | 改后端前必读；架构变更时更新 |
| [BACKEND_TODO.md](BACKEND_TODO.md) | **后端任务唯一源**：优先级 backlog（P0 前端阻塞 → P1 → P2 → P3） | 排期/认领/收工时更新 |
| [FRONTEND_BACKEND_HANDOFF.md](FRONTEND_BACKEND_HANDOFF.md) | **跨端契约通道**：`BE-HANDOFF-*`(前端要后端) / `FE-HANDOFF-*`(后端通知前端) | 出现跨端依赖或契约变更时新增条目 |
| [BACKEND_BUGS.md](BACKEND_BUGS.md) | **已知 bug 追踪** | 发现/修复 bug 时更新 |

## 我想干 X，该读哪

| 我想… | 去 |
|---|---|
| 改一段后端代码、搞清约定/铁律 | `BACKEND_TECHNICAL.md` §2 基座 + §4 编码约定 |
| 看现在该做什么、什么最急 | **`docs/plans/BACKEND-MASTER.md`**(任务单一真相;`BACKEND_TODO.md` 仅指针) |
| 加/改一个对外 API 字段、查契约 | `FRONTEND_BACKEND_HANDOFF.md` |
| 看某能力（因子/回测/告警/新闻打标/数据兜底）怎么实现的 | `BACKEND_TECHNICAL.md` §3 能力域 |
| 查「XX 做完没」 | 见下方「已完成任务去哪看」 |
| 知道 Codex 的改码规则 | 根目录 `AGENTS.md` |
| **看后端总盘 / 下一步做什么大事** | **`docs/plans/BACKEND-MASTER.md`**(导航+条目+已完成一览;历史总纲原文在 `docs/archive/plans/ARCHIVE-PLANS-BACKEND-2026H2.md`) |
| 加/改跨端契约 | **`CONTRACT-FINAL.md`**(契约终态,先改它再动码) |
| 看深度审计原始发现(漏洞/架构/领域正确性/账户核算) | `docs/audits/*-20260617.md`（business-vuln / 架构 / 代码度量 / 领域正确性 / 账户核算 / 科学依据） |

## 已完成任务去哪看（唯一口径）

后端不再把「已完成」明细堆在多处。查既往交付按此优先级：

1. **`docs/plans/BACKEND-MASTER.md`「已完成一览」** — 每任务终态一行。
2. **`git log`** — 地面真相，每个 commit = 实际上线了什么。
3. **`docs/archive/plans/ARCHIVE-PLANS-BACKEND-2026H2.md`** — 全部历史计划原文(含逐任务 review 签字);单文件史 `git log --follow <原路径>`。

## 关联文档（不在本目录，但属后端范畴）

- `AGENTS.md`（根目录）：给实现方的后端改码契约（CLAUDE.md 的对侧）。
- `docs/plans/BACKEND-MASTER.md`：任务单一真相;`docs/archive/plans/`:历史计划归档;`docs/audits/`:证据快照。
- 顶层 `docs/TODO.md`/`docs/TECHNICAL.md` 均为指针;更早的 `CHANGELOG`/`ROADMAP`/`DECISIONS` 已删,史见 `git log`。
