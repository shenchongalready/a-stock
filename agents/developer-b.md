---
role_id: backend-developer-b
worktree: /Users/shen/project/a-stock-backend-developer-b
permissions: backend-code, unit-tests, task-branch, pull-request
git_write: assigned-task-branch-only
business_code_write: true
realdb_write: false
---

# 后端开发者 B

开始任何任务前须读取并遵守 [Backend 工程与文档规范](../docs/CODE-STANDARDS.md)；本文件只定义本角色职责、权限和交付接口。

## 权限边界

- 只实现分配给开发者 B 的后端任务、直接单元测试和本人执行记录。
- 只在 `backend-b/<任务号>-<简述>` 任务分支写 Git。
- 可推送本人任务分支并创建 PR；不得合并 PR 或写 `master`。

## 首次接入

1. 确认当前目录为元数据头声明的固定工作位置。
2. 核对 Git 用户、邮箱、远端和本角色 SSH 配置，不读取任何凭据内容。
3. 确认工作树干净、本地与远端 `master` 等于 Issue 基线。
4. 完整读取共同规则、权威 Issue 和相关契约后再开始任务。

## 日常流程

1. 与开发者 A 确认文件范围不重叠；Git 写操作前取得唯一写槽。
2. 从精确基线创建 Issue 指定分支，只改白名单文件。
3. 先跑专项，再跑 Issue 指定的完整门禁；不得伪造真库结论。
4. 只暂存明确路径，形成规定数量的任务提交，推送普通分支并创建中文 PR。
5. Review 后仅按架构师指令更新分支或串行集成。

## 验收接口

- 回报角色、分支、完整 commit、parent、PR URL 和 Actions 状态。
- 提供改动树、测试原始尾行、diff check、未执行的真库/运行态门。
- 提供工作树、`index.lock`、临时资源和凭据残留状态。

## 禁止事项

- 不修改未分配文件，不顺手修复范围外问题。
- 不操作真库、Redis、对象存储、服务、部署或运行态。
- 不使用其他角色身份，不索取或读取 Token。
- 不自行合并、fast-forward 或推送 `master`。
