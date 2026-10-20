# 运维

## 部署

暂无。原来的部署流程在自建 GitLab 的 `a-stock/a-stock-deploy` 仓库里（GitLab CI 驱动），2026-10-20 迁到 GitHub 时没有迁过来，本仓库目前没有部署脚本。

和部署有关、留在本仓库里的文件：

| 文件 | 用途 |
| --- | --- |
| `backend/docker/Dockerfile` | 后端镜像 |
| `backend/compose.dev.yml` | 本地开发用的依赖服务（TimescaleDB、Redis、MinIO），密码是开发默认值 |
| `frontend/Dockerfile`、`frontend/Caddyfile` | 前端镜像和静态站点服务 |

## 发版和回滚

有部署流程以后，每次上线打 `deploy-YYYYMMDD-HHMMSS` 标签并推送（`git push origin --tags`），出了问题能对上是哪次提交。

## 构建依赖（关自建 GitLab 之前要处理）

- `backend/docker/Dockerfile` 的基础镜像来自 `registry.a-stock.cc/a-stock/a-stock-deploy/python-base`，是自建 GitLab 自带的镜像仓库。GitLab 关掉以后后端镜像就构建不了，要先把基础镜像挪到别的镜像仓库，再改 Dockerfile 和 `backend/tests/unit/test_backend_dependency_lock.py` 里对应的那行。
- `backend/docs/`、`frontend/docs/` 里有几处 Issue 和规范链接指向 `git.a-stock.cc`，GitLab 关掉以后会失效。

## 代码仓库

GitHub 私有仓库 `shenchongalready/a-stock`，默认分支 `main`，不用 CI。2026-10-20 由 GitLab 上的 `a-stock-backend`、`a-stock-frontend` 两个仓库合并而来，两边 master 的提交历史都保留；CI、仓库治理和角色流程文件在合并前已经删掉。
