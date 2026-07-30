# Backend 未完成任务

本文件只列未完成事项。每个任务只出现一次并只有一个状态；完整规格、执行证据和讨论保存在对应 Gitea Issue/PR。完成、取消或被替代的任务从本文件删除，不迁入历史区。

## API 与契约

### ATTRIBUTION-SNAPSHOT-V1-PUBLIC

- 状态：HOLD
- 权威输入：[CONTRACT-FINAL.md](CONTRACT-FINAL.md) 的 K-35 归因快照章节。
- 边界：Phase A 的 immutable versions、input generation、fenced worker 与 admin shadow 已由实现提交 `8f431b85fbfbd2cc933d53a9e7eb6a172c5fc2c7` 交付，并在 actual master `bcde4bbdd8a8cc94ff2f041833e5308aaad960fb` 完成合批真核；普通用户 snapshot GET/refresh、公开 freshness 元数据和旧同步读面退出尚未授权。
- 下一步：另立 Issue，先证明 shadow canonical、数据新鲜度、前端消费者和回滚门，再批准公开切换。

## 数据与迁移

### BE-BOOTSTRAP-DB-ROLE-001

- 状态：BACKLOG
- 权威 Issue：[Backend #10](https://git.a-stock.cc/a-stock/a-stock-backend/issues/10)。
- 缺口：迁移 064 的角色密码 SQL 在非空密码路径存在绑定歧义；迁移 065 的默认权限 owner 仍固定为单一角色。
- 下一步：由 Backend Architect 先裁定 forward-fix 迁移与 bootstrap helper，锁定密码安全、owner 白名单、disposable 数据库验证和无生产写边界，再派开发。

## Worker 与 scheduler

当前没有已授权且未完成的独立任务。新任务必须先建立 Gitea Issue，并遵守六队列、scheduler 唯一 owner 和发布后逐队列验证门。

## 研究与量化

### K-38-CAPACITY-CALIBRATION

- 状态：BLOCKED
- 权威输入：TCA 当前实现与冻结的合成压力证据。
- 缺口：真实 `trade_plan_fills → account_trades` 合格样本不足；合成标签只能验证不变量，不能唯一裁定生产 impact/capacity 参数。
- 下一步：先完成真实成交 provenance 与时间留出采集；达到预注册样本门后另立校准 Issue。不得用合成结果或回测结果冒充真实成交标定。

## 账户与核算

当前没有已授权且未完成的独立任务。账户估值、成交、持仓、现金与回退语义以现行实现和 `CONTRACT-FINAL.md` 为准。

## 新闻与外部 Provider

### NEWS-SEARCH-READ-MODEL-V1

- 状态：DEFERRED
- 权威输入：[CONTRACT-FINAL.md](CONTRACT-FINAL.md) 的 `DEFER NEWS SEARCH` 章节。
- 缺口：现有 PostgreSQL 四臂读面无法在不牺牲短词、历史召回、排序和 cursor 的前提下满足性能门。
- 下一步：重新激活必须另立规格，采用可重建、版本化、last-good 的专用派生读模型，并通过 shadow 双读、逐字等价、cursor generation fencing、增量追平和回滚门。不得继续微调旧四臂 SQL 或缩减召回。

## 工程治理

### DOCS-RESET-BE-001

- 状态：IN_PROGRESS
- 权威 Issue：[Backend #15](https://git.a-stock.cc/a-stock/a-stock-backend/issues/15)。
- 范围：将 Backend 文档收敛为本目录中的稳定入口，迁移仍有效内容，删除重复和过时文档，并建立 fail-closed repository policy。
- 完成条件：governance CI、文档结构与链接专项、契约正文零语义漂移、来源清单和业务源码零漂移、SRE Architect exact-SHA Review 与受控集成全部成立。
