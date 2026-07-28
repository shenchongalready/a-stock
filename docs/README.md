# 前端文档(从这里开始)

> 灵机终端**新前端**(浅色重写)文档入口。前端 = React 18 + Vite + TS + Tailwind。
> 设计真相:`web-next/投研终端-重构.dc.html`(Claude Design 稿)。后端文档在 `docs/backend/`。
> 最近更新:2026-07-21。任务状态只以 `FRONTEND-MASTER.md` 为准；handoff 的历史 `OPEN/ACTION` 字样不可直接当成当前待办，必须与 master 产物、执行记录和真核终态交叉核。

## 固定文档集(默认 append、不新建)
| 文档 | 作用 |
| --- | --- |
| [FRONTEND_DEV_GUIDE.md](FRONTEND_DEV_GUIDE.md) | **开发守则**:栈/设计系统/铁律/数据层架构/接后端/禁忌/分支工作流。新前端 dev 第一份必读(建议设为新 `web/` 的 `AGENTS.md`) |
| [FRONTEND_TECHNICAL.md](FRONTEND_TECHNICAL.md) | 设计系统(浅色 token 全表)+ 9 页 IA + 组件/数据/可信铁律 |
| [FRONTEND_ARCHITECTURE.md](FRONTEND_ARCHITECTURE.md) | **架构总图**:项目结构 + 跨切面概览 + MVP 切分 |
| [FRONTEND_SPECS.md](FRONTEND_SPECS.md) | **详细规格(实现级)**:五态/动作层/上下文权限/realtime/AI图表/性能治理,规划到不用再做决策 |
| [PAGESPEC.md](PAGESPEC.md) | 9 页结构规格(区块 + 对接端点 + `.dc.html` 行号) |
| [../plans/FRONTEND-MASTER.md](../plans/FRONTEND-MASTER.md) | **任务单一真相**(导航+条目+backlog;`FRONTEND_TODO.md` 仅指针) |
| [FRONTEND_BUGS.md](FRONTEND_BUGS.md) | 可复现 bug |
| [../backend/FRONTEND_BACKEND_HANDOFF.md](../backend/FRONTEND_BACKEND_HANDOFF.md) | 跨端契约通道(`FE-HANDOFF-*`/`BE-HANDOFF-*`) |
| [../backend/CONTRACT-FINAL.md](../backend/CONTRACT-FINAL.md) | **契约终态**；新 api/schema 以当前条目 + 实现为准 |
| [../backend/FE-HANDOFF-026-contract-snapshot.md](../backend/FE-HANDOFF-026-contract-snapshot.md) | 2026-06 的历史接口快照，仅供追溯，不作当前 route/schema 真相 |

## 文档公约
默认 append 不新建:新能力→TECHNICAL 能力图 + PAGESPEC 对应页;改约定→TECHNICAL/GUIDE;跨端→HANDOFF(契约终态→`../backend/CONTRACT-FINAL.md`);bug→BUGS。**任务一律进 `docs/plans/FRONTEND-MASTER.md` 条目,禁新建 per-task 计划文件**(2026-07-08 改定)。活文档只写现状,历史去 git log / `docs/archive/plans/ARCHIVE-PLANS-FRONTEND-2026H2.md`。

## 新 IA(9 页)
今日 `/` · 个股 `/s/:code` · 决策中心 `/decision` · 组合 `/portfolio` · 发现 `/discover` · 市场 `/market` · 研究中心 `/lab` · 个人设置 `/settings`(齿轮) · 运维 `/ops`(ADMIN-only)。
单一真相源:决策/到价/复盘→决策中心;持仓/风险/估值→组合;新闻/榜单/资金/事件→市场;找机会→发现;研究/研报/量化→研究中心;个人 LLM Profile/登录会话→设置;系统数据源/同步/审计→Ops;Today 只摘要+跳转。

## 我想干 X 该读哪
| 我想… | 去 |
| --- | --- |
| 开始写新前端 / 搞清约定铁律 | `FRONTEND_DEV_GUIDE.md` |
| 设计系统 token / 架构 | `FRONTEND_TECHNICAL.md` |
| 实现某一页 | `PAGESPEC.md` + `web-next/投研终端-重构.dc.html` |
| 接后端 / 查端点字段 | `../backend/CONTRACT-FINAL.md` + `../backend/FRONTEND_BACKEND_HANDOFF.md`，再核当前实现 |
| 回提后端缺口 | `../backend/FRONTEND_BACKEND_HANDOFF.md` 写 `FE-HANDOFF-*` |
| 看该做什么 | `FRONTEND_TODO.md` |
