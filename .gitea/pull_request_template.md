# 变更摘要

- 任务 / Issue：
- 实现角色：
- 分支：
- exact commit SHA：
- parent / merge-base：

## 范围

修改文件和用户可见行为：

明确未修改：

## 证据分类

- 静态与契约：
- 定向测试（命令、files/tests）：
- 完整门禁：
- Network / 请求数：
- 性能 / DOM / 资源释放：
- 视觉 / 可访问性：

## 运行态

- 部署、重启、迁移、真库或 Provider 变化：无 / 有（附授权与 revision）
- 仍需独立验收：
- 未执行项及原因：

## Teardown 与仓库卫生

- 临时文件/服务/数据的清理：
- `git status --short`：
- `index.lock`：
- 凭据、缓存、日志或生成物残留：

## 回滚

- PR 未合并：
- 已合并但未发布：
- 已进入运行态：

## 提交前确认

- [ ] 仅含 Issue 白名单，相对基线为预期提交数
- [ ] API/schema/query key/请求数量无未声明漂移
- [ ] 行为变更有正反例，未删测、skip、retry 或放宽阈值
- [ ] `make policy` 与任务门禁通过
- [ ] 视觉变更仅更新精确受影响 golden 并人工目检
- [ ] 未读取或提交凭据、缓存、日志和用户资产
- [ ] 等待 Frontend Architect exact-SHA Review，不自行合并
