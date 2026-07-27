# 后端 Bug / 已知问题

> 后端已知 bug 与缺陷的追踪清单。新 bug 加到「未解决」，修完移到「已解决」。
> 条目格式：`BUG-NNN 标题` + 状态/优先级/发现日期/现象/根因(如已知)/处理。
> 最近更新：2026-06-16。

---

## 未解决

### BUG-002 每日实体消歧任务静默全失败（`LLMResponse` 当字符串解析）

- 状态：OPEN　优先级：**中（静默降级·功能实际不工作）**　发现日期：2026-07-09（C-LEGACY backlog 清理·A-1 sweep 撞出）
- 现象：`run_entity_disambiguation_db`（`news_entity_linking_service.py:553-562`）的 `llm_call` **直接 `return client.chat(...)`**——`client.chat()` 返 `LLMResponse` 对象但签名标 `-> str`；下游 `run_entity_disambiguation` 对返回值 `json.loads(str(raw)…)` 解析 **对象 repr**、必抛/失败 → 每个歧义链**安全失败**、只写 `last_attempt_at`，**永不 resolve**。
- 影响：A-1 实体链接把歧义先落 `confidence=0.55/text_name` 待「每日任务升级」，但该每日任务**一直静默失败** → 0.55 歧义**从未被升级/消歧**，长期累积。
- 根因：`llm_call` 少取 `.content`（返回整个 `LLMResponse`）。
- 处理：`llm_call` 改 `return client.chat(...).content`（一行）+ 单测（断言解析走 content；object-response 不当字符串；malformed 安全降级不静默吞）。A 型·登 MASTER `BUG-DISAMBIG-CONTENT`。（Codex 2026-07-09 sweep 已用 `.content` 临时绕过清了 12 条存量，但生产默认入口未修。）

### BUG-001 测试输出有 `StarletteDeprecationWarning: install httpx2 instead`

- 状态：OPEN　优先级：低（不影响功能）
- 现象：`pytest` 输出一条 Starlette/httpx 弃用警告。
- 根因：测试用的 `TestClient`/httpx 版本提示迁移；非业务代码问题。
- 处理：随依赖升级一并处理即可，不阻塞。已记入 `docs/plans/BACKEND-MASTER.md` 搁置 backlog（原指针 `BACKEND_TODO.md §C` 已死·2026-07-09 改指）。

> 当前无影响功能的后端 bug。后端优化 P0–P3 合并后快速集 0 xfailed、integration 全绿。

---

## 已解决

### BUG-000 `_risk_flags` 旧签名导致测试 xfail

- 状态：RESOLVED（2026-06-14，收尾任务 C-1）
- 现象：`tests/test_account001.py::test_unknown_industry_does_not_trigger_false_overload` 直接调用私有 `_risk_flags()` 用旧签名，缺 `factor_budget`/`stress_tests`，曾被标 `xfail`。
- 根因：**测试债务，非生产 bug**——排查确认唯一生产调用点 `build_portfolio_risk_exposure()` 已正确传参，其它调用方只读 exposure 输出。
- 处理：更新测试补中性 `factor_budget={}`/`stress_tests={}`、移除 `xfail`，断言未弱化，未改生产签名。快速集恢复 0 xfailed。
