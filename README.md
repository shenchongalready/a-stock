# A-stock 前端独立仓

A 股智能投研终端的前端代码、测试、视觉基线与前端技术文档。仓库根目录就是
Vite 应用根目录，不使用 `web/` 二次嵌套。

## 仓库边界

本仓负责：

- React 18、Vite、TypeScript、Tailwind 前端实现；
- React Query 数据消费、zod 契约边界和前端状态管理；
- Vitest、Ladle、Playwright 视觉测试；
- 前端架构、规格、代码规范和角色工作流；
- `contracts/backend/` 中经审核导入的后端契约快照。

本仓不负责后端源码、数据库迁移、Python 依赖、生产部署编排、真库操作和运行凭据。
跨仓需求必须用 Issue 记录 exact SHA、契约差异、属主和验收结果。

当前仓由已审核冻结源导入：`SOURCE-MANIFEST.json` 记录 765 个来源条目；仓内保留
163 张视觉 golden 和 `design/reference/` 下两份设计参考。该 manifest 是来源身份证明，
不得随业务开发改写。

## 目录

| 路径 | 用途 |
| --- | --- |
| `src/` | 应用、页面、领域特性、共享组件、API、状态与测试 |
| `public/` | 静态资源 |
| `e2e/` | Playwright 视觉规格与 163 张 golden |
| `contracts/backend/` | 审核后的后端契约快照 |
| `design/reference/` | 两份只读设计参考 |
| `docs/` | 前端架构、规格、路线图与代码规范 |
| `agents/` | 共同规则与四角色职责 |
| `scripts/` | 构建、审计和仓库策略工具 |
| `.gitea/` | 中文 Issue/PR 模板 |

## 角色

先读 [AGENTS.md](AGENTS.md) 和 [共同规则](agents/COMMON.md)。

| 角色 | 固定目录 | 常态分支 | 主要职责 |
| --- | --- | --- | --- |
| Frontend Architect | `/Users/shen/project/a-stock-frontend-architect` | `architecture/<task>` | 规格、架构、exact-SHA Review |
| Frontend Developer A | `/Users/shen/project/a-stock-frontend-developer-a` | `frontend/<task>` | 非重叠任务实现与本人 PR |
| Frontend Developer B | `/Users/shen/project/a-stock-frontend-developer-b` | `frontend/<task>` | 非重叠任务实现与本人 PR |
| Frontend Verifier | `/Users/shen/project/a-stock-frontend` | `master` | 最新 master 独立验收，只读 Git |

Developer A/B 共享同一 `.git`，Git 写操作必须串行；开发角色不得直推 master。

## 首次初始化

```bash
cd /Users/shen/project/a-stock-frontend-developer-a
test "$(cat .node-version)" = "22.17.0"
node --version
npm --version
npm ci
make policy
npm run gate
```

要求 Node `22.17.0`、npm `11.16.0`。若版本或依赖策略不符，先修环境，不绕过
`devEngines` 或锁文件。

## 常用门禁

```bash
make policy             # 仓库策略正反例 + 当前仓扫描
npm run lint            # TypeScript + ESLint
npm run test            # 全量 Vitest
npm run build           # production build
npm run ladle:build     # 组件目录 build
npm run gate            # 固定完整门
npm run gate:visual     # 完整门 + Playwright 视觉
```

视觉变化只更新直接受影响的 golden，并在 390px/1280px、浅色/暗色下逐张目检。
禁止批量重拍无关基线。

## 三仓交接

1. **前端仓 → 后端仓**：用 Issue 提交端点、字段、状态或性能缺口，附前端 exact SHA、
   契约快照版本、Network 证据和期望响应；前端不猜形。
2. **后端仓 → 前端仓**：后端先发布审核后的契约与实现 SHA，前端再更新
   `contracts/backend/` 并补 schema、fixture 和消费测试。
3. **前后端仓 → 运行与交付仓**：只交付已 Review 的 exact SHA、镜像/构建证据、
   配置需求、回滚和运行态验收清单；业务仓不直接改生产编排。

每次交接都必须区分代码已完成、CI 已通过、运行态已验证和待验证，不能互相替代。

## 开发入口

- [代码规范](docs/CODE-STANDARDS.md)
- [路线图](docs/ROADMAP.md)
- [前端架构](docs/FRONTEND_ARCHITECTURE.md)
- [前端技术规范](docs/FRONTEND_TECHNICAL.md)
- [跨切面规格](docs/FRONTEND_SPECS.md)

任务以中文 Issue 为权威。一任务一分支、一最终提交、一个 PR；Review PASS 前不得合并。
