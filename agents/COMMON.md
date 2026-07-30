# 前端独立仓共同规则

## 1. 权威来源

- 当前中文 Issue 是任务范围、验收门、回滚和角色分工的权威规格。
- `docs/TASKS.md` 只索引未结束 Issue，不承载完整规格或历史流水。
- `docs/CODE-STANDARDS.md` 是前端工程规范唯一入口。
- `docs/FRONTEND_ARCHITECTURE.md` 描述现行结构与所有权；
  `docs/PAGESPEC.md` 描述现行页面信息架构和契约消费。
- API 只消费 `contracts/backend/` 中经审核导入的快照；契约缺口必须走跨仓 Issue。

## 2. 仓库与权限边界

- 仓库根目录就是前端应用根目录。
- 本仓可维护前端代码、测试、视觉资产和前端治理；不接收后端源码、数据库迁移、
  生产部署入口、运行凭据或真库职责。
- `SOURCE-MANIFEST.json` 是来源身份证明，不随普通开发改写。
- 禁止读取或引入 `.ua/`、旧知识图谱、备份、凭据和其他角色的私有现场。

## 3. 固定工具链与门禁

- Node `22.17.0`、npm `11.16.0`，安装使用 `npm ci`。
- 影响分类统一为 docs、governance、application，混合变更取最高等级。
- `make policy`、`npm run gate` 和 `npm run gate:visual` 的适用范围由当前 Issue 与
  统一 selector 决定；不得删测、skip、retry、sleep 或放宽预算求绿。
- 生成的依赖、构建、覆盖率、浏览器报告和临时文件不得提交。

## 4. Git、PR 与验收

- Developer A/B 使用固定 worktree 和互不重叠的 `frontend/<task>` 分支。
- 共享 `.git` 的写操作严格串行；操作前核对 `index.lock`，完成后立即释放写槽。
- 一任务一最终提交，只显式暂存白名单；禁止 `git add -A`、直推 master、自行合并。
- 实现者用本人身份创建中文 PR。流程固定为：
  `classified CI → exact-SHA Review → integrate-ff → 独立验证 → release eligibility → finalize-ff`。
- Architect 不自审本人治理提交；Verifier 无 Git 写权；Bot 和 Finalizer 不提供审批旁路。

## 5. 证据与升级

- 静态、测试、视觉、性能、运行态和未执行项必须分开回报，不把推断写成通过。
- 未授权时不部署、不重启、不迁移、不写真库、不调用真实 Provider。
- 契约或产品口径不明交 Frontend Architect；CI、权限、远端、发布或仓库边界异常交
  SRE Architect。需要扩大白名单时先停写并更新 Issue。
