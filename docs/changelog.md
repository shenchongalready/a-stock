# 变更记录

按日期倒序，每次上线或一组改动写一条。

## 2026-10-20

- 下线全部线上环境：生产 VM101（a-stock.cc）、预发布 VM108、自建 GitLab（VM102，含镜像仓库 `registry.a-stock.cc`）、CI runner VM107、监控 VM104，以及香港 VPS 上的对应转发。生产数据和镜像按用户决定不保留，重构后从头采集。后端镜像因基础镜像在已删除的镜像仓库里，暂时构建不了，见 `docs/operations.md`。
- 从自建 GitLab 迁到 GitHub 私有仓库 `shenchongalready/a-stock`：后端放 `backend/`，前端放 `frontend/`，两边 master 的提交历史都保留。迁移时用的版本：后端 `97ee32d`（09-06），前端 `b3accdf`（08-03），后来补齐，见下面一条。
- 删掉 CI、仓库治理和角色流程文件（`.gitea/`、`ci/`、`agents/`、`AGENTS.md`、`Makefile`、`SOURCE-MANIFEST.json`、仓库策略检查和对应测试），只保留业务代码。
- 按账号模板（`project-template`）补上根目录的 `.gitignore`、`docs/operations.md` 和本文件。
- 关自建 GitLab 前补齐代码：上面的迁移版本是本地旧克隆，GitLab 上更新。从 GitLab 只读导出两边 master 合进来——后端多 1 个提交 `99df314`（显式指定数据源出网路由），前端多 8 个提交到 `0048c99`（全是 CI、治理和 README，业务代码没变，CI 文件照旧删掉）。生产镜像对应的提交：前端 `0048c99`、后端 `183df24`，现在都能在本仓库查到。
