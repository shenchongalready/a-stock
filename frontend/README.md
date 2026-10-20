# A-stock 前端

A 股智能投研终端的 React 18、Vite、TypeScript 前端独立仓。仓库根目录就是应用根目录，
不再嵌套第二层前端目录。

## 仓库边界

本仓负责页面与交互、API 契约消费、前端状态、组件、测试和视觉基线。
`contracts/backend/` 是导入的只读契约快照，不是后端契约权威源。本仓不包含
后端源码、数据库迁移、生产部署编排、真库操作或运行凭据。

163 张视觉 golden 和 `design/reference/` 下两份设计参考均为受保护资产。

## 稳定入口

- [文档导航](docs/README.md)
- [开放任务](docs/TASKS.md)
- [前端架构](docs/FRONTEND_ARCHITECTURE.md)
- [代码规范](docs/CODE-STANDARDS.md)
- [页面规格](docs/PAGESPEC.md)

## 工具链

Node 固定 `22.17.0`，npm 固定 `11.16.0`，依赖安装只使用 `npm ci`。

```bash
npm run gate
npm run gate:visual
```

前端不得猜测后端字段；后端字段以 `contracts/backend/` 和后端仓 `a-stock-backend` 的契约为准。
