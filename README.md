# A-stock 前端

A 股智能投研终端的 React 18、Vite、TypeScript 前端独立仓。仓库根目录就是应用根目录，
不再嵌套第二层前端目录。

合并请求门禁由 `a-stock-deploy` 的 GitLab 组级 Pipeline Execution Policy 统一提供；本仓不维护 `.gitlab-ci.yml`。

## 仓库边界

本仓负责页面与交互、API 契约消费、前端状态、组件、测试、视觉基线和前端工程治理。
`contracts/backend/` 是经审核导入的只读契约快照，不是后端契约权威源。本仓不包含
后端源码、数据库迁移、生产部署编排、真库操作或运行凭据。

`SOURCE-MANIFEST.json` 记录拆仓来源身份；163 张视觉 golden 和
`design/reference/` 下两份设计参考均为受保护资产。

## 稳定入口

- [文档导航](docs/README.md)
- [开放任务](docs/TASKS.md)
- [前端架构](docs/FRONTEND_ARCHITECTURE.md)
- [代码规范](docs/CODE-STANDARDS.md)
- [页面规格](docs/PAGESPEC.md)
- [角色导航](AGENTS.md)

任务范围以中文 Issue 为准，`docs/TASKS.md` 只索引尚未结束的 Issue，不复制任务规格。

## 角色

| 角色 | 固定目录 | 常态分支 | 主要职责 |
| --- | --- | --- | --- |
| Frontend Architect | `/Users/shen/project/a-stock-frontend-architect` | `architecture/<task>` | 规格、架构、exact-SHA Review |
| Frontend Developer A | `/Users/shen/project/a-stock-frontend-developer-a` | `frontend/<task>` | 非重叠任务实现与本人 PR |
| Frontend Developer B | `/Users/shen/project/a-stock-frontend-developer-b` | `frontend/<task>` | 非重叠任务实现与本人 PR |
| Frontend Verifier | `/Users/shen/project/a-stock-frontend` | `master` | 已 Review 且已集成提交的独立验收 |

完整职责见 `agents/`。开发、Review、集成和验收必须由授权角色分离；Bot 不提供真人审批。

## 工具链与门禁

Node 固定 `22.17.0`，npm 固定 `11.16.0`，依赖安装只使用 `npm ci`。

```bash
make policy
npm run gate
npm run gate:visual
```

CI 影响等级由同一 selector 判定：普通文档运行轻量门，治理变更运行治理门，应用变更
运行完整门。具体要求以本页链接的代码规范和当前 Issue 为准。

## 交付流程

一项工作对应一个中文 Issue、一个任务分支、一笔最终提交和一个 PR：

`classified CI → exact-SHA Review → integrate-ff → 独立验证 → release eligibility → finalize-ff`

跨仓需求必须在对应仓 Issue 中记录 exact SHA、契约版本、属主、验证和回滚。前端不得
猜测后端字段，也不得获得生产发布控制权。
