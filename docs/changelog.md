# 变更记录

按日期倒序，每次上线或一组改动写一条。

## 2026-10-20

- 从自建 GitLab 迁到 GitHub 私有仓库 `shenchongalready/a-stock`：后端放 `backend/`，前端放 `frontend/`，两边 master 的提交历史都保留。迁移时用的版本：后端 `97ee32d`（09-06），前端 `b3accdf`（08-03）。
- 删掉 CI、仓库治理和角色流程文件（`.gitea/`、`ci/`、`agents/`、`AGENTS.md`、`Makefile`、`SOURCE-MANIFEST.json`、仓库策略检查和对应测试），只保留业务代码。
- 按账号模板（`project-template`）补上根目录的 `.gitignore`、`docs/operations.md` 和本文件。
