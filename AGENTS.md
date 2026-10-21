# AI 协作说明

Claude Code 和 Codex 共用这份说明（`CLAUDE.md` 引用本文件）。账号通用规则在 `~/.claude/CLAUDE.md`（Codex 读的 `~/.codex/AGENTS.md` 是同一份）。
细节以 README、`docs/` 和 `backend/docs/`、`frontend/docs/` 为准。括号里是来源。

## 项目

A 股智能投研终端，一个仓库两部分：

- `backend/`：Python 3.11，依赖用 uv（`uv.lock`），数据库迁移在 `alembic/`，公开契约在 `contracts/`。
- `frontend/`：React 18 + Vite + TypeScript，Node `22.17.0`、npm `11.16.0`，依赖只用 `npm ci` 装。

## 改完怎么检查

- 跑 `scripts/check.sh`，它按改到的部分执行下面两条（前端只在本地装的依赖和 `package-lock.json` 对不上时才 `npm ci`）；推送时全局 pre-push 钩子也会自动跑，没过推不上去。`CHECK_ALL=1` 全跑。（10-21 用户定）
- 提交前用 `cross-review` 让另一个 AI 审一遍（规则在全局 `~/.claude/CLAUDE.md`）。
- 后端：`cd backend && uv run pytest -m unit -q`。本地要数据库、Redis、MinIO 时用 `backend/compose.dev.yml`（密码是开发默认值）。
- 前端：`cd frontend && npm ci && npm run gate`（类型检查、lint、依赖策略、单元测试、构建）；改了界面再跑 `npm run gate:visual`。

## 规矩

- 前端不猜后端字段：以 `backend/contracts/` 和 `frontend/contracts/backend/` 的契约为准；后端改了契约，前端那份同步更新。（frontend/README.md 原有规定）
- 数据库结构只通过 `backend/alembic/` 的迁移改。
- 目前**没有线上环境，也没有部署流程**：生产（PVE VM101）、预发布、自建 GitLab 和监控都在 2026-10-20 下线删除，生产数据按用户决定没有保留（见 docs/operations.md）。用户要上线时先说明这一点，商量好部署方式再动手。
- 后端基础镜像所在的 `registry.a-stock.cc` 已经删除，`backend/docker/Dockerfile` 现在构建不了；要构建先按 docs/operations.md 的"构建依赖"换基础镜像。
