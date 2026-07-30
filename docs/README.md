# 前端文档

本目录只保留当前 React 应用的五个稳定入口，中文为主，不保存历史任务流水。

| 文档 | 唯一职责 |
| --- | --- |
| [TASKS.md](TASKS.md) | 尚未结束的中文 Issue 索引 |
| [FRONTEND_ARCHITECTURE.md](FRONTEND_ARCHITECTURE.md) | 现行结构、依赖方向、状态与请求所有权 |
| [CODE-STANDARDS.md](CODE-STANDARDS.md) | 前端工程规范唯一入口 |
| [PAGESPEC.md](PAGESPEC.md) | 当前页面 IA、区块、状态与契约消费 |
| [README.md](README.md) | 本表与文档维护规则 |

后端契约只读快照位于 `../contracts/backend/`。跨仓缺口进入对应仓的中文 Issue，
不得在本目录复制契约权威正文或维护平行 handoff 台账。

## 维护规则

1. 任务规格写入 Issue；`TASKS.md` 只保留未结束项及下一动作。
2. 结构和所有权变化更新架构文档；页面 IA 或契约消费变化更新页面规格。
3. 永久工程约束只进入代码规范，README 与角色文件只提供路由和职责接口。
4. 已完成状态从 `TASKS.md` 删除，历史通过 Git 与 Issue/PR 追溯。
5. 不建立归档目录、任务专属 Markdown、第二份规范或旧工具提示文档。
