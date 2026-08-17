# 后端仓共同规则

所有角色开始任务前都必须读取 [Backend 工程与文档规范](../docs/CODE-STANDARDS.md)。本文件只保留跨角色的权限、Git 与验收接口，不复制工程规范正文。

## 权威链

- 权威任务必须是本仓 Issue，规格须给出精确基线 SHA、允许范围、禁止范围、验收门和回滚条件。
- 实现证据必须绑定精确提交 SHA。Review、真库验证和运行态验证不得把不同提交的结论混用。
- `master` 只接受经 Review 的任务提交；开发者不得直接推送或合并 `master`。

## 仓库边界

- 本仓只维护后端业务代码、后端契约、迁移、后端测试和后端治理文件。
- 前端源码、生产部署入口、密钥、日志、备份、截图、个人工具缓存和旧仓 Git 历史不得进入本仓。
- 缺少权限或证据时必须失败并升级，不得换身份、借凭据、伪造 PASS 或绕过门禁。

## Git 串行规则

开发者 A、开发者 B 和架构师共享同一 Git 元数据。任何 `switch`、`add`、`commit`、`rebase`、`merge`、`worktree` 变更或推送前，必须取得唯一 Git 写槽并确认：

1. 其他角色没有 Git 写操作在途。
2. 工作树状态与任务现场相符。
3. 共享 Git 目录不存在 `index.lock`。
4. 只暂存 Issue 允许的明确路径，禁止 `git add -A`。

Git 写槽只覆盖 Git 操作，不扩大文件、真库或运行态权限。

## 迁移期 migration-writer 例外（WO-P1-02 登记）

- **身份**：本例外仅适用于 GitLab 用户 `astock-deploy-backend-ops`。其 Backend Project Developer membership 由 P1 Owner 窗口授予，授权来源为 a-stock-deploy Work Item #8（WO-P1-02）。
- **工作位置**：仅使用独立固定 worktree `/root/.astock/wo-p1-02/a-stock-backend`；不得占用或复用 Developer A/B 的工作位置，也不得借用 Developer A/B 或其他角色的凭据。
- **允许动作**：本例外仅允许以下三项：
  1. 创建迁移任务 Issue；Issue 必须引用 a-stock-deploy Work Item #8。
  2. 从当时的 `master` 创建 `backend/<Issue号>-<简述>` 分支。
  3. 在所绑 Issue 明确的文件写面内提交变更并发起 canary 或 governance MR。
- **禁止事项**：不得 approve、merge 或直接写入 `master`；不得修改 CI/CD 配置、Runner、membership 或保护分支设置；不得借用、代持、共享或出借任何身份凭据。
- **有效期与撤销**：本例外仅在 P0–P4 迁移期有效。撤销点为 WO-P5-03：专职 writer 接管时，由 Owner 撤销 `astock-deploy-backend-ops` 的 Backend membership，并从 `AGENTS.md` 删除本角色登记、从本文件删除本节。
- **冲突裁决**：本节仅对上述三项允许动作生效；其他行为继续服从既有规则。身份、任务、Issue、文件写面或权限无法唯一确定时，必须 fail-closed 停止。

## 证据分类

- **静态证据**：diff、来源清单、策略检查、格式与依赖锁。
- **单元/逻辑证据**：开发者在任务 worktree 执行，不接触真库或生产服务。
- **真库证据**：仅真库验证者在 Review 后的 `master` 上执行。
- **运行态证据**：仅获授权的运维角色执行；本仓角色文档不授予部署、重启或切流权限。

任何一类证据缺失都应标为待验证，不得用另一类证据替代。

## PR 与验收接口

- PR 必须引用 Issue、基线 SHA、HEAD SHA、变更范围、测试原始结果、未执行门、teardown 和回滚说明。
- Review 必须针对精确 HEAD SHA；HEAD 变化后原批准失效。
- 含迁移或运行态影响的任务，PR 合入不代表最终 PASS，仍须等待对应验证结果。
- 真核完成后由集成负责人推送已批准的 `master`，并关闭对应 PR；开发者不得自行点击合并。

## 通用禁止事项

- 不得读取、复制、打印或传播 Token、私钥、密码和连接串。
- 不得通过浏览器登录、其他角色身份或临时脚本绕过角色权限。
- 不得清理不属于本任务的未跟踪文件或他人现场。
- 不得在失败后自动扩大修复范围；应保留证据并回报权威 Issue。
