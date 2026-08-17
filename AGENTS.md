# 后端仓角色路由

本文件只负责把成员路由到对应角色说明，不承载角色权限、流程或验收正文。

## 读取顺序

1. 所有角色先读 [共同规则](agents/COMMON.md)。
2. 再读唯一 [Backend 工程与文档规范](docs/CODE-STANDARDS.md)。
3. 最后按当前固定工作位置读取且只读取一个角色文件。

| role_id | 固定工作位置 | 角色说明 |
| --- | --- | --- |
| `backend-architect` | `/Users/shen/project/a-stock-backend-architect` | [后端架构师](agents/architect.md) |
| `backend-developer-a` | `/Users/shen/project/a-stock-backend-developer-a` | [后端开发者 A](agents/developer-a.md) |
| `backend-developer-b` | `/Users/shen/project/a-stock-backend-developer-b` | [后端开发者 B](agents/developer-b.md) |
| `backend-realdb-verifier` | `/Users/shen/project/a-stock-backend` | [真库验证者](agents/realdb-verifier.md) |
| `backend-migration-writer` | `/root/.astock/wo-p1-02/a-stock-backend` | [迁移期 migration-writer 例外（WO-P1-02 登记）](agents/COMMON.md#迁移期-migration-writer-例外wo-p1-02-登记) |

工作位置与角色不一致、角色无法唯一确定或任务没有权威 Issue 时，立即停止，不进行文件、Git、真库或运行态写操作。
