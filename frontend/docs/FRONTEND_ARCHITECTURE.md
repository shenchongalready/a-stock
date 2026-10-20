# 前端架构

本文只描述当前 React 应用的结构、依赖方向和状态所有权，不记录任务状态、提交历史或
实施流水。永久工程约束见 `CODE-STANDARDS.md`，页面组成见 `PAGESPEC.md`。

## 1. 运行结构

入口由 `src/main.tsx` 装配 `AppProviders` 与 `AppRouter`。Provider 顺序为：

`ErrorBoundary → QueryClientProvider → ThemeProvider → AuthProvider → MarketBoundaryRefresh → QuoteProvider`

`src/app/router.tsx` 使用 React Router data router；登录、Today、个股、决策、组合、
发现、市场、研究、设置、Ops 和 NotFound 都是独立 lazy chunk。受保护路由统一经过
`RequireAuth`，登录页经过 `GuestOnly`，页面不自行复制鉴权。

## 2. 目录与依赖方向

```text
src/
  app/          应用壳、路由、Provider、鉴权、主题和导航
  pages/        路由级组合，不承载通用数据实现
  features/     按业务域组织的视图、表单与局部状态
  components/   共享 UI、数据呈现和图表原语
  api/
    hooks/      React Query 查询、写入和失效策略
    schemas/    zod 运行时契约
    msw/        测试契约与 fixture
  lib/          无业务页面所有权的纯函数和小型生命周期基座
  state/        仅客户端 UI 偏好
```

依赖方向固定为 `pages → features → components/api/lib`。`api/hooks` 消费
`api/client` 与 `api/schemas`；schema 不依赖组件；通用组件不反向依赖页面或业务
feature。跨域复用必须落到有明确语义和所有权的公共层，不能通过 facade 形成循环。

## 3. 服务端状态与缓存所有权

React Query 是服务端状态唯一前端所有者。query key 必须包含影响响应身份的账户、
代码、筛选、limit 和 cursor；URL 保存可分享的页面选择，组件本地 state 只保存临时
交互。不得把同一服务状态复制到组件、全局 store 和 query cache。

查询由领域 hook 发起并在 zod 边界校验。列表信封通过 `parseListEnvelope` 或
`unwrapList` 处理；坏项、部分项和坏信封必须显式进入部分成功或错误态，不能用类型
断言伪造成功。Mutation 的 query 失效使用具名策略，页面不得扩大全局刷新域。

缓存失效与 refetch 是两件事：inactive query 可以只标陈旧，活跃请求数必须受测试
约束。账户、标的或 generation 改变时，旧请求必须 Abort 或由 owner 丢弃迟到结算。

## 4. 传输、鉴权与公开错误

`src/api/client.ts` 只负责 URL、JSON/FormData 传输、CSRF、cookie、超时、统一信封
解包和 401 事件；业务 schema 位于 `api/schemas`。认证 generation、写冻结和
`/auth/me` 协调由 auth coordinator 与 AuthProvider 所有。

不可信错误必须经过公开投影，原始 detail、路径、SQL、Provider 文本和敏感值不得进入
DOM、toast、console、URL、storage 或 Query/Mutation cache。Abort、超时、冲突和普通
失败保持不同语义，是否重试由各层既定所有者决定。

## 5. 异步动作所有权

- `useSingleFlight` 只提供实例级同 key 原始 Promise 复用，不拥有 toast、缓存或 Abort。
- `useOwnedAsyncAction` 只隔离 scope/generation、pending 和迟到结算。
- `useAsyncTaskMutation` 负责 dispatch、409 接续、精确 `/tasks/{id}` 轮询和终态。
- Action Queue 与 Auth 保留各自跨 hook 协调器，不并入万能 mutation wrapper。

首意图、不同 key 并行、失败释放、关闭重开和 A→B→A 必须由消费测试固定。卸载不等于
任意取消写请求；取消权仍由请求 owner 和服务端幂等边界共同决定。

## 6. 行情、时钟与可见性

实时行情由 `QuoteProvider` 单轮询 fan-out，页面只通过 quote hooks 订阅，禁止每页
独立轮询。市场阶段由统一 market clock 计算，并在边界触发白名单刷新；隐藏标签、
移动端不可见时钟和卸载状态不得持续做无价值工作。

读取面必须区分实时、收盘、过期、缺失和异常时间。价格冻结、状态标签和来源徽标不可
因没有新响应而冒充实时。

## 7. 展示系统与资源

语义 token 是浅色、暗色、涨跌、生命周期、层级和焦点的唯一颜色来源。主题偏好只存
allowlist 值，并在 React 挂载前 bootstrap。数字统一由格式原语处理合法零、null、
全精度 title 和红涨绿跌。

时序图统一使用 `SuperChart`；主题或数据重建前释放旧实例，卸载后清理 chart 与
observer。长表使用虚拟化或服务端分页；`LazyMount` 只延迟不影响首屏的区块，并负责
observer 清理。

## 8. 页面与状态边界

页面文件只组合对应 feature。加载、空、错误、过期、部分成功五态由共享 DataBlock
原语和领域视图共同承担；权限、目标模式、撤回、未接入和只读终态必须 fail closed。
AI 结论没有引用或置信度时不得补造，所有执行动作均为模拟或记录，不连接真实券商下单。

## 9. 测试分层

- 纯函数、schema、query key 和状态机使用 Vitest。
- hook 与表单使用 RTL/MSW 固定请求、缓存、Abort、ownership 和安全边界。
- 视觉原语与关键页面使用 Ladle 和 Playwright 覆盖浅色/暗色、390px/1280px。
- 路由清单、敏感状态、依赖、仓库边界和影响分类由治理门 fail closed。
- 性能硬门使用预热、多样本和隔离统计；共享 Runner 单样本只作 telemetry。
