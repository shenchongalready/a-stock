# A-stock

A 股智能投研终端。

## 文档

- [运维](docs/operations.md)：部署、发版、构建依赖、代码仓库
- [变更记录](docs/changelog.md)
- [后端文档](backend/docs/README.md)、[前端文档](frontend/docs/README.md)

## 目录

| 目录 | 内容 |
| --- | --- |
| [`backend/`](backend/README.md) | 后端：API、领域服务、数据库迁移（Alembic）、契约和测试（Python） |
| [`frontend/`](frontend/README.md) | 前端：React 18 + Vite + TypeScript |

## 本地开发

两个目录各自独立构建和测试，命令见各自的 README：

```bash
cd backend && pytest -m unit -q
cd frontend && npm ci && npm run gate
```

前端按 `backend/contracts/` 和 `frontend/contracts/backend/` 的契约对接后端。

## 约定

账号通用约定见 [CONTRIBUTING.md](https://github.com/shenchongalready/.github/blob/main/CONTRIBUTING.md)：密钥只放 `.env`，提交前用 gitleaks 检查，不用 CI。
