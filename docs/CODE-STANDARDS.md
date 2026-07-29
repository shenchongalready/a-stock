# 前端代码规范

本文件是 A-stock 前端代码规范单一入口。任务 Issue 可以增加更严格的局部门，但不得
降低本规范。架构细节参见 `FRONTEND_ARCHITECTURE.md`、`FRONTEND_TECHNICAL.md`
和 `FRONTEND_SPECS.md`。

本仓继承
[共同工程规范（a-stock-deploy@b46e1f45494d56b274041a1c6f0d99656fdb605f）](https://git.a-stock.cc/a-stock/a-stock-deploy/src/commit/b46e1f45494d56b274041a1c6f0d99656fdb605f/docs/CODE-STANDARDS.md)。
共同规范负责跨仓安全、设计与交付下限；本文件只补充前端领域规则，可以更严格，
不得弱化共同边界，也不复制共同规范正文。

## 1. 固定工具链与可重复构建

- Node 固定 `22.17.0`，npm 固定 `11.16.0`，包管理器只使用 npm。
- 安装使用 `npm ci`；`package-lock.json` 是依赖解析真值，不手改、不隐式刷新。
- 不接受未审核的运行时版本漂移，不用其他包管理器或全局依赖替代仓内门禁。
- 日常完整门为 `npm run gate`；视觉变更执行 `npm run gate:visual`。
- 仓库治理执行 `make policy`，策略失败必须修根因。

## 2. TypeScript 与 API 边界

- `strict` 始终开启。公共函数、hook、组件 props 和跨模块返回值使用明确类型。
- API 响应必须经过 zod 或既有 schema 严格解析，再由 `z.infer` 导出类型。
- 禁止 `as T`、双重断言或非空断言猜测响应结构；未知数据先验证。
- 数字、布尔和枚举默认 non-coercive；`null`、缺失、零和空字符串的业务语义分开。
- 列表单坏项可按契约诚实跳过并显示 partial；整对象失败进入错误/空态，不能伪造默认值。
- schema 变更必须同步真实 fixture、合法/非法测试和所有消费方。

## 3. 依赖方向与模块边界

生产依赖保持：

```text
pages → features → components → lib
             ↘ api / state
```

- `pages/` 只组合页面结构，不重复 fetch、parse、轮询或领域状态机。
- `features/` 拥有领域交互与领域组件，不跨页反向引用。
- `components/` 是共享视觉/数据原语；`components/ui` 不依赖业务域。
- `lib/` 保持纯函数和通用模型，不导入页面或特性。
- API schema 不反向依赖 hook；测试工具不得进入生产 bundle。

新抽象必须有明确名称，并至少满足一项：

1. 消除已经存在的真实重复；
2. 强制安全、Schema 或契约边界；
3. 隔离可替换依赖；
4. 拥有独立生命周期。

两个以上真实消费者可以证明“真实复用”，但不是安全、Schema、契约、依赖隔离或
生命周期抽象的硬前置。单消费者只要承担上述必要边界也可以成立。继续禁止万能
wrapper、纯转发层和字符串猜 key。

## 4. 数据请求、缓存与异步所有权

- 一个端点一份 schema、一组具名 hook；页面不直接复制 client 调用。
- React Query key 必须稳定、可审计，账户/标的/分页等身份进入 key。
- 切换身份、路由或分页时取消旧请求；迟到响应不得覆盖新身份。
- 报价统一由 Quote Center 批量扇出；禁止页面独立固定轮询。
- 轮询必须精确绑定任务或资源，终态、超时、失败、隐藏和卸载后停止。
- mutation 保持 single-flight/owned action 语义，失败释放锁；成功只失效明确领域。
- 禁止全量 QueryCache 扫描、无界 key、N+1、后台无价值 refetch 或全局 invalidate。

## 5. 完整用户流程、五态与数据诚实

设计、实现和验收必须覆盖完整用户流程：

```text
入口 → 理解 → 操作 → 等待 → 反馈 → 结果可见 → 失败恢复 → 再次进入
```

不能只证明单屏或单次成功路径正确。身份、账户、路由、分页、前后台切换、取消、
迟到响应、人工重试和恢复后的最终状态都必须保持同一业务真义。

每个数据块都必须表达：

1. loading：形状稳定的局部骨架；
2. empty：区分真空、待操作和未配置；
3. error：安全中文摘要与可用的人工重试；
4. stale：保留旧数据并显示新鲜度；
5. partial/degraded：明确覆盖、缺项和降级口径。

- 显示服务端 `as_of`、交易日、来源、coverage 和 freshness，不用浏览器当前时间冒充。
- `source`、`as_of`、`confidence`、`partial` 和 `degraded` 必须来自契约或明确派生，
  缺失时诚实降级，不由前端补造。
- `null` 显示 `—`，合法零必须显示 0；单位由契约决定，不本地反推。
- AI 结论必须有置信度和引用；缺引用不渲染断言，缺置信度显示未知。
- 不用 mock、邻行数据、均值乘数量或部分列表外推全局真值。

## 6. 视觉一致性

- 浅色优先，暗色只通过同名 semantic token 覆盖；组件不分叉两套样式。
- 浅色、暗色、390px 和 1280px 必须表达相同的信息层级、状态和动作，不靠隐藏
  关键内容换取无溢出。
- 页面和组件禁止 raw hex、随手 px、内联方向色和未审核 shadow。
- 红涨绿跌只表达价格/盈亏方向；风险、估值和好坏评级使用独立状态色。
- 小字号涨跌文本使用可达 AA 的 text token；图形和大字号使用签名 token。
- 间距、圆角、字体、表面、边框、焦点和状态统一走 tokens/Tailwind 语义类。
- 新增共享视觉原语必须有 Ladle story；视觉变化只更新精确受影响 golden。

## 7. 数字、表格与图表

- 数字统一使用 `<Num>`/格式化原语，启用 `tabular-nums`，`null` 不伪装为 0。
- 全精度放入安全 `title`；关键数值不得与 `truncate` 或 `overflow-hidden` 组合。
- 货币精确值不缩写；量级值可按规范使用万/亿，单位必须同屏明确。
- 长表使用虚拟化 `DataTable`，常见规模下 DOM 有界；排序/筛选不得在 render 中重复放大。
- 时序图统一 `SuperChart`；非时序可用既有 visx/d3 原语。
- 禁止重新引入 `recharts` 或第二套图表系统。

## 8. 组件、hook、抽象与文件规模

- 活跃主文件 `<300` 行、组件/hook/helper `≤80` 行是 Review 触发阈值，不是机械
  失败门，也不是必须拆分的充分条件。
- 超过阈值时必须说明职责是否内聚、状态 owner、拆分代价和测试边界；只有拆分能
  减少概念、耦合或重复工作时，才按业务边界拆 View、Section、Model、Hook 或具名子组件。
- 状态 owner、DOM 顺序、aria、请求、Abort、timer/listener 和缓存语义必须随拆分保持。
- 组件 props 只承载所需数据和动作，不透传整个 QueryClient、store 或响应大对象。
- 重复 UI 先判断是否属于共享层；一次性领域结构留在 `features/`。
- 禁止只为压缩行数制造 wrapper、helper、透传组件、配置层或平行状态。
- 文件规模裁决不得弱化完整用户流程、五态、可访问性、视觉一致性和性能门。

## 9. 可访问性与交互

- 每个 dialog 有真实 accessible name，焦点进入、Esc、关闭和恢复遵循 Radix 语义。
- 键盘可完成导航、筛选、分页和表单提交；焦点环使用 semantic token。
- 图标按钮必须有可读名称；不可用态同时表达原因，不只靠颜色。
- 外链只经过统一安全 URL 裁决，使用 `noopener noreferrer`；坏 URL 降为静态文本。
- loading、错误、成功和异步进度使用合适的 live region，避免重复 toast。
- 390px 与 1280px 都不能出现裁切、横向溢出或隐藏关键动作。

## 10. 错误、安全与合规

- 原始 API `detail`、路径、SQL、provider 信息、token marker 和 stack 不进入
  DOM、title、aria、toast、console、storage 或 Query/Mutation cache。
- 公共错误只投影固定中文类别和审核通过的结构化 reference。
- `AbortError` 不弹失败 toast；timeout、业务失败和取消保持不同语义。
- 凭据只由安全运行环境提供，不写入源码、`.env`、日志、截图、Git 配置或测试 fixture。
- Markdown 禁 raw HTML，经过净化；敏感信息不进入视觉基线。
- 产品没有真实下单能力；前端不得伪造券商接口、成交成功或代客执行。

## 11. 简洁与全链路性能

“简洁”按更少的概念、状态、转换、请求和渲染工作衡量，不按代码行越少越好：

- 同一服务状态只能有一个 owner，不在组件 state、store 和 Query cache 维护平行真相。
- 禁止重复请求、重复解析、重复轮询、重复序列化和无界 DOM；可复用能力进入已有公共层。
- 局部优化若把 CPU、内存、请求或等待成本转移到 API、Provider、浏览器或后续页面，
  仍判为退化。
- 不以缩短代码为由牺牲五态、类型、数据诚实、可访问性或失败恢复。

性能验收覆盖完整链路：

```text
用户操作 → 请求 → API/Provider → schema 校验 → 状态更新
→ 浏览器主线程 → 用户可见结果
```

异步任务还必须覆盖派发、排队、精确轮询、终态结果和失败恢复。按场景记录
P50/P95/max、请求数、payload、CPU、峰值内存、DOM、长任务和用户可见完成时间；
不能用局部函数耗时替代全链路结论。

- route、重图表和大型弹窗按需加载；首屏外区域使用既有 LazyMount。
- 常见业务规模下单个主线程长任务目标 `<50ms`，长表 DOM 和缓存保持有界。
- input、行情 tick 和任务更新使用窄订阅，不触发无关页面大面积 commit。
- timer、listener、observer、AbortController 和 Promise map 在终态/卸载后回到基线。
- hidden 标签页暂停无价值轮询和展示时钟；恢复合并刷新，禁止回放风暴。
- 性能硬门必须预热、使用隔离的多样本稳定统计并输出原始值；共享 Runner 的单样本
  wall time 只作 telemetry，不得单独判定性能回归。
- 禁止只保留最佳样本、删除离群点、失败后重跑求绿或用提高阈值掩盖退化。

## 12. 测试规范

- 纯函数/model/helper 必有 Vitest；hook 使用真实 QueryClient 和可控异步。
- 行为改动覆盖成功、失败、空、边界、取消、迟到、重复触发和人工重试。
- 契约测试同时覆盖合法真形与非对象、错误类型、未知枚举等反例。
- 组件测试断言用户可见语义和请求计数；不得只测实现细节。
- 视觉测试覆盖关键状态、浅/暗和 390px/1280px，并人工目检。
- 禁止 `skip`、删除承重断言、失败后 retry、固定 sleep 或放宽阈值求绿。
- 测试必须清理本人创建的 observer、timer、DOM、QueryClient 和临时文件。

## 13. Git、Issue 与 PR

- 当前 Issue 是任务白名单。实现前记录 exact master、分支、身份、远端和工作树。
- Developer A/B 使用 `frontend/<task>` 分支，共享 Git 写操作串行。
- 一任务一最终提交，只显式暂存任务文件；提交后核 `git diff --name-status`。
- PR 使用中文标题/正文，包含 exact SHA、parent、范围、证据、运行态、teardown 和回滚。
- Review 只对 exact SHA 生效；更新提交后必须重新 Review。
- 不直推 master、不自行合并、不绕过红灯；最终集成由当前批次流程明确放行。

## 14. Review 清单

- 范围：仅 Issue 白名单，无业务外溢或生成物。
- 契约：schema、fixture、单位、状态和 URL/body 保持真义。
- 可信：五态、来源、as-of、partial/degraded、AI 引用完整。
- 交互：键盘、焦点、取消、重复提交、迟到响应和错误恢复可验证。
- 性能：请求数量、DOM、commit、timer/listener/observer 与缓存不扩大。
- 视觉：semantic token、红涨绿跌、390/1280、浅/暗无无关漂移。
- 测试：正反例、邻接、完整 gate 和视觉门真实执行。
- 安全：raw detail、凭据、外链、Markdown 和日志均 fail closed。
- Git：一提交、exact parent、工作树卫生、无 `index.lock`，未自行合并。
