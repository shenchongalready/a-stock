# AI 协作说明

Claude Code 和 Codex 共用这份说明（`CLAUDE.md` 引用本文件）。账号通用规则在 `~/.claude/CLAUDE.md`（Codex 读的 `~/.codex/AGENTS.md` 是同一份）。
细节以 README、`docs/` 和 `backend/docs/`、`frontend/docs/` 为准。括号里是来源。

## 项目

A 股智能投研终端，一个仓库两部分：

- `backend/`：Python 3.11，依赖用 uv（`uv.lock`），数据库迁移在 `alembic/`，公开契约在 `contracts/`。
- `frontend/`：React 18 + Vite + TypeScript，Node `22.17.0`、npm `11.16.0`，依赖只用 `npm ci` 装。

## 改完怎么检查

- 后端：`cd backend && uv run pytest -m unit -q`。本地要数据库、Redis、MinIO 时用 `backend/compose.dev.yml`（密码是开发默认值）。
- 前端：`cd frontend && npm ci && npm run gate`（类型检查、lint、依赖策略、单元测试、构建）；改了界面再跑 `npm run gate:visual`。

## 规矩

- 前端不猜后端字段：以 `backend/contracts/` 和 `frontend/contracts/backend/` 的契约为准；后端改了契约，前端那份同步更新。（frontend/README.md 原有规定）
- 数据库结构只通过 `backend/alembic/` 的迁移改。
- 目前**没有部署流程**：原来的发布在自建 GitLab 的 a-stock-deploy 里，没迁过来（见 docs/operations.md）。用户要发布时先说明这一点，商量好方式再动手。
- 后端 Docker 基础镜像还依赖自建 GitLab 的镜像仓库 `registry.a-stock.cc`，改 Dockerfile 或关 GitLab 之前先看 docs/operations.md。
