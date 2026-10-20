# 运维

## 现状：没有线上环境（2026-10-20 起）

a-stock 目前**没有任何线上环境**，代码等重构后再重新上线。10-20 撤掉的东西：

| 撤掉的 | 原来是什么 | 数据 |
| --- | --- | --- |
| 生产环境 | 家里 PVE 上的 VM101 `astock-prod`：API、前端、调度和 worker、TimescaleDB、Redis、MinIO，对外是 `https://a-stock.cc` | 用户决定**不保留**：数据库、MinIO 对象和生产镜像都没留备份，重构后数据从头采集 |
| 预发布环境 | VM108 `astock-staging` | 没有数据 |
| 自建 GitLab | VM102：代码、CI、镜像仓库 `registry.a-stock.cc`；VM107：CI runner | 代码已全部迁到本仓库；CI 和镜像不要了 |
| 监控 | VM104：Grafana、告警 | 不要了 |
| 公网入口 | 香港 VPS 上 a-stock.cc、git、registry、monitor 的转发，以及回家的 WireGuard 隧道 | 香港 VPS 本身保留；阿里云 DNS 里这几个域名的记录也保留，仍指向香港 VPS，但打开已经没有服务 |

## 部署

暂无。原来的发布流程在自建 GitLab 的 `a-stock/a-stock-deploy` 仓库里（GitLab CI 驱动），没有迁过来。重构后要重新上线时，按账号约定做一个固定的发布入口（参照 qqbot 的 `scripts/deploy.sh`、rice_ball 的 `ops/release.py`），不要临时写一次性脚本。

和部署有关、留在本仓库里的文件：

| 文件 | 用途 |
| --- | --- |
| `backend/docker/Dockerfile` | 后端镜像（**目前构建不了**，见下面"构建依赖"） |
| `backend/compose.dev.yml` | 本地开发用的依赖服务（TimescaleDB、Redis、MinIO），密码是开发默认值 |
| `frontend/Dockerfile`、`frontend/Caddyfile` | 前端镜像和静态站点服务 |

## 发版和回滚

有部署流程以后，每次上线打 `deploy-YYYYMMDD-HHMMSS` 标签并推送（`git push origin --tags`），出了问题能对上是哪次提交。

## 构建依赖

- `backend/docker/Dockerfile` 的运行时基础镜像是 `registry.a-stock.cc/a-stock/a-stock-deploy/python-base`，它所在的镜像仓库已经随自建 GitLab 一起删掉了，**现在后端镜像构建不了**。要构建时，把基础镜像换成官方的 `python:3.11-slim-bookworm`（按 digest 固定），同时改 `backend/tests/unit/test_backend_dependency_lock.py` 里检查这一行的测试；原 python-base 额外装过哪些系统库已经查不到了，换完在本机构建一次、在容器里跑后端测试，缺什么系统库再在 Dockerfile 里补。
- 前端用的是官方的 `node`、`caddy` 镜像，不受影响。uv 来自 `ghcr.io/astral-sh/uv`，也不受影响。
- `backend/docs/`、`frontend/docs/` 里有几处 Issue 和规范链接指向 `git.a-stock.cc`，已经打不开了。

## 代码仓库

GitHub 私有仓库 `shenchongalready/a-stock`，默认分支 `main`，不用 CI。2026-10-20 由 GitLab 上的 `a-stock-backend`、`a-stock-frontend` 两个仓库合并而来，两边 master 的提交历史都保留；CI、仓库治理和角色流程文件在合并前已经删掉。下线前生产在跑的版本（前端 `0048c99`、后端 `183df24`）都能在本仓库查到。
