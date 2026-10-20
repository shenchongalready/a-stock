# A-stock

A 股智能投研终端。

| 目录 | 内容 |
| --- | --- |
| [`backend/`](backend/README.md) | 后端：API、领域服务、数据库迁移（Alembic）、契约和测试（Python） |
| [`frontend/`](frontend/README.md) | 前端：React 18 + Vite + TypeScript |

两个目录各自独立构建和测试，命令见各自的 README。前端按 `backend/contracts/` 和 `frontend/contracts/backend/` 的契约对接后端。

2026-10-20 从自建 GitLab 的 `a-stock/a-stock-backend` 和 `a-stock/a-stock-frontend` 合并过来，两边的提交历史都保留；
CI、仓库治理和角色流程文件在合并前已经删掉。
