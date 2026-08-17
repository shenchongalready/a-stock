# 前端独立仓角色导航

本文件只负责把任务路由到正确角色，不承载角色正文、业务规格或代码规范。

开工时按顺序阅读：

1. [共同规则](agents/COMMON.md)
2. 与当前身份对应的角色文件：
   - [Frontend Architect](agents/architect.md)
   - [Frontend Developer A](agents/developer-a.md)
   - [Frontend Developer B](agents/developer-b.md)
   - [Frontend Verifier](agents/verifier.md)
   - [Frontend Migration Writer](agents/COMMON.md#迁移期-migration-writer-例外wo-p1-02-登记)（role_id：`frontend-migration-writer`；固定工作位置：`/root/.astock/wo-p1-02/a-stock-frontend`）
3. [前端代码规范](docs/CODE-STANDARDS.md)
4. 当前 Issue 指定的固定技术文档与任务白名单

任务规格以当前 Issue 为准；Issue 与旧导入文档冲突时，执行 Issue 中明确更新的
仓库、角色、worktree、分支和路径规则。任何跨角色或跨仓变更都必须先走升级接口，
不得自行扩大权限。
