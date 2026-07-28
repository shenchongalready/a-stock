# 前端独立仓共同规则

## 1. 权威来源

- 当前 Issue 是任务范围、验收门和角色分工的最高规格。
- `docs/CODE-STANDARDS.md` 是前端代码规范单一入口。
- `docs/FRONTEND_ARCHITECTURE.md`、`docs/FRONTEND_TECHNICAL.md`、
  `docs/FRONTEND_SPECS.md` 描述现行业务架构；出现历史路径时以当前 Issue 为准。
- API 契约只从 `contracts/backend/` 的审核快照消费；跨仓缺口以 Issue 交接，
  不在前端猜字段或补假数据。

## 2. 仓库边界

- 本仓根目录就是前端根目录，不再嵌套 `web/`。
- 可维护前端代码、测试、设计参考和前端文档；后端源码、迁移、Python 锁文件、
  生产部署入口、运行凭据和真库不进入本仓。
- `SOURCE-MANIFEST.json` 是切仓来源身份证明，不得修改。
- 禁止读取或引入 `.ua/`、历史知识图谱、旧仓日志、备份或凭据。

## 3. 固定工具链与门禁

- Node `22.17.0`、npm `11.16.0`，安装使用 `npm ci`。
- 日常完整门为 `npm run gate`；视觉变更另跑 `npm run gate:visual`。
- 仓库治理门为 `make policy`，不得通过删测、跳过、retry、sleep 或放宽预算求绿。
- 命令产生的 `node_modules/`、`dist/`、coverage、Playwright 报告和临时文件不得提交，
  交付前按任务要求清理。

## 4. Git 与 PR

- Developer A/B 使用固定独立 worktree 和互不重叠的 `frontend/<task>` 分支。
- 共享 `.git` 的 commit、rebase、merge、worktree/branch 变更严格串行；
  操作前确认无 `index.lock` 和其他 Git 写者，完成后立即释放写槽。
- 一任务一最终提交，只显式暂存 Issue 白名单；禁止 `git add -A`、直推 master、
  自行合并或改写他人提交。
- 实现者用自己的角色身份推送普通任务分支并创建中文 PR。PR 必须绑定 exact SHA，
  等待 Frontend Architect Review 与既定验收。

## 5. 证据与安全

- 回报区分静态证据、测试证据、视觉证据、运行态证据和未执行项，不把推断写成通过。
- 不读取、打印或落盘 Token、Cookie、私钥和其他凭据；敏感值不得进入日志、截图、
  DOM、缓存或测试快照。
- 任务未授权部署、服务重启、迁移、真库写或真实 Provider 调用时，一律不执行。
- teardown 只清理由当前任务创建且可精确识别的临时资源，不处理用户资产。

## 6. 升级原则

遇到跨白名单、契约不明、身份/远端不符、基线漂移、门禁不稳定或运行态风险时，
立即停止可变更操作，把 exact SHA、原始错误和最小事实报告给 Frontend Architect；
仓库边界、权限或发布问题同时升级给 SRE Architect。
