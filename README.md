# A-stock 后端独立仓

本仓保存 A-stock 后端服务及其契约、迁移、测试和治理规则。当前仓由已审核的冻结快照导入；`SOURCE-MANIFEST.json` 是导入内容、权限和对象身份的不可变清单。

合并请求门禁由 `a-stock-deploy` 的 GitLab 组级 Pipeline Execution Policy 统一提供；本仓不维护 `.gitlab-ci.yml`。

## 仓库边界

- **包含**：`src/` 后端代码、`alembic/` 迁移、`contracts/` 后端契约、`tests/` 后端测试及必要治理文件。
- **不包含**：前端业务源码、生产部署与切流能力、密钥、日志、备份、截图、个人缓存和旧仓 Git 历史。
- 导入来源不得在仓库骨架任务中格式化或修补；任何业务变化必须由后续独立 Issue 授权。

## 目录

| 路径 | 用途 |
| --- | --- |
| `src/` | 后端应用、领域服务和基础设施 |
| `alembic/` | 数据库迁移定义 |
| `contracts/` | 后端公开契约产物 |
| `tests/` | 单元、集成和真库测试 |
| `agents/` | 模型无关的角色规则 |
| [Backend 文档入口](docs/README.md) | 当前架构、任务、契约与规范导航 |
| [Backend 工程与文档规范](docs/CODE-STANDARDS.md) | Backend 唯一工程与文档规范 |
| `.gitea/` | 中文 Issue 与 PR 模板 |
| `scripts/check_repository_policy.py` | 仓库边界和来源完整性门 |
| `SOURCE-MANIFEST.json` | 冻结来源清单 |

## 角色

| 角色 | 主要职责 | Git/真库边界 |
| --- | --- | --- |
| 后端架构师 | Issue、契约、exact-SHA Review、集成顺序 | 不写业务代码，不操作真库 |
| 后端开发者 A | 分配的后端实现与单元测试 | 只写本人任务分支 |
| 后端开发者 B | 与 A 非重叠的并行实现与单元测试 | 只写本人任务分支 |
| 后端真库验证者 | Review 后主树真核与证据 | 不写代码或 Git |

入口仅用于路由，完整职责见 [AGENTS.md](AGENTS.md) 和 `agents/`；所有角色统一遵守上表所列的唯一工程规范。

## 首次初始化

1. 克隆后端仓主树并核对远端 `master` 的精确 SHA。
2. 由仓库管理员一次性建立架构、开发者 A、开发者 B 的固定 worktree。
3. 每个角色在各自 worktree 配置独立 Git/SSH 身份；不得共享凭据。
4. 运行 `make repository-policy` 验证来源清单和仓库边界。
5. 读取权威 Issue，再从指定基线创建任务分支。

真库验证者直接使用主树，不创建额外 worktree。

## 常用门禁

```bash
make repository-policy
make test-governance
pytest -m unit -q
git diff --check <base>...HEAD
```

业务任务以 Issue 给出的更严格命令为准。开发者的逻辑测试不替代真库或运行态验证。

## 仓库策略正反例

| 类型 | 示例 | 结果 |
| --- | --- | --- |
| 正例 | 新增 Issue 允许的中文角色文档，来源清单及 1,502 个来源项不变 | PASS |
| 正例 | 开发者在独立 worktree 修改获批后端文件并只推任务分支 | PASS |
| 反例 | 修改来源文件的一个字节、执行权限或 symlink 目标 | FAIL |
| 反例 | 新增未批准路径、前端源码、生产部署入口或 secret-like 文件 | FAIL |
| 反例 | 重复 `role_id`/worktree、缺少权限头或把角色正文写入根路由 | FAIL |
| 反例 | 在角色、worktree 或分支中使用模型/供应商专属名称 | FAIL |

策略采用封闭白名单；不能证明安全的路径或内容默认失败。

## 三仓交接

- 后端仓只输出经 Review 的 HTTP/事件/数据契约及版本化证据。
- 前端仓消费公开契约，不把前端源码复制进本仓。
- 运维仓消费已批准的 release SHA 和迁移清单；本仓不提供生产部署入口。
- 跨仓变化先建立对应 Issue，记录提供方 SHA、消费方验证和回滚边界；不得靠未提交文件或口头约定传递。

当前模块边界见 [Backend 当前架构](docs/ARCHITECTURE.md)，未完成事项见 [Backend 未完成任务](docs/TASKS.md)。
