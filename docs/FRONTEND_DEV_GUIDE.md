# 前端开发指南(灵机终端 · 新前端)

> 给前端开发(Claude/Codex)读。这是新前端从零重写的**唯一守则**——栈、设计系统、铁律、数据层架构、接后端、禁忌。
> 架构师出方向/规格/review,开发实现;**不直接改后端**。设计真相:`web-next/投研终端-重构.dc.html`(Claude Design 稿,只搬设计不搬格式)。
> 创建:2026-06-24(浅色重写起点)。

## 0. 任务一句话
把 `web-next` 那套 Apple-clean 浅色设计,用 **React + Vite + TS** 从零实现成接真后端的投研终端;数据层也全新最优写法,**实现对象 = `docs/backend/FE-HANDOFF-026-contract-snapshot.md` 的 130 端点 + zod 字段 shape**。

## 1. 栈(固定)
- **React 18 + Vite + TypeScript + Tailwind**(设计 token 进 Tailwind theme / CSS 变量)。
- 数据:**React Query** + 轻量 typed `api` client + **zod 边界(全端点)**。
- 图表:**lightweight-charts**(封 `SuperChart`)。**禁 recharts / 第二套图库。**
- 原语:Radix、React Hook Form + zod、date-fns、cmdk。**禁** MUI/AntD/Chakra、`.dc.html` 的 `{{}}` 运行时、aurora/glow/粒子装饰。

## 2. 设计系统(浅色 Apple-clean,来自 web-next)
**铁律变更:浅色优先**(旧"暗色优先"作废)。
- **表面**:页面底 `#f5f5f7`;卡片 `#fff` + `border:1px solid rgba(0,0,0,0.07)` + `radius 16`;**高亮卡(指数条/市场带)用深色 `#0a0e14`**(浅底上的深色焦点块)。
- **文字**:主 `#1d1d1f` / 次 `#6e6e73` / 弱(标签/来源/时间)`#86868b`。
- **涨跌(红涨绿跌,务必)**:涨/正 = 红 `#e8403a`;跌/负 = 绿(**统一为一个** `#0a9d5a`,别再混 `#1aaf5d`)。**走语义 token,禁组件内硬编码方向。**
- **状态/品牌**:实时 `#0e7490`(深色卡上用亮版 `#38d5ff`);品牌/可点 `#3551d1`(hover `#3f5ee0`)。除涨跌/状态/可点外**零彩色**。
- **间距阶**:`--sp-1..8 = 4/8/12/16/20/24/32/40`,严格用阶值,禁随手 px。
- **排版**:界面 system sans;**一切数字(价格/涨跌/金额/代码/时间)等宽 + `tabular-nums`**,右对齐、不截断。每块一个主角数字,其余下沉。

## 2.5 复用铁律 / 共享层先行(最重要 —— 旧前端的教训)
旧前端死在**每页内联样式 + 复制粘贴区块**,所以任何改动都是"这儿补一点那儿补一点"、永不成系统。新前端**强制**:

- **单一真相,改一处全站生效**:每个颜色/间距/字号/圆角只在 **token** 定义一次;每个重复 UI 结构只有**一个共享组件**;页面 = **纯组合**(拼共享组件 + 接 hook),**零页面级 raw 样式、零复制区块**。
- **自检红线**:写页面时若你在**内联写 style / 复制上一段区块**——停,**抽成共享组件/token**再用。
- **共享层先行(P1 在 P2 之前)**:先把 atoms→molecules→organisms 全建好,页面只许组合。新页缺组件 → 先加共享组件,再用。
- **数据层同理 DRY**:一个 api client、一端点一 zod、一端点一 hook、一个报价中心——**禁页面内重复 fetch/parse/轮询**。

**共享组件清单(web-next 实测重复数 → 必收成 1 个)**:
- **token**:配色(含涨跌,**禁内联 hex**,实测红 8 + 绿 5 处散落)、`--sp` 间距、圆角、字号。
- **atoms**:`<Num>`(等宽 `tabular-nums` + 红涨绿跌,**设计稿没有、强制新增**)、`<Label>`/`<Meta>`(灰字 164 处)、`<Dot>` 状态点、`<Tag>`/`<Badge>`、`<Button>`。
- **molecules**:`<Card>`/`<Panel>`(卡壳 **109 处**)、`<DarkPanel>`(深色焦点卡 **22 处**)、`<SectionHeader>`(**37 处**)、`<StatCell>`(label+大数读数)、`<StockRow>`(可点个股行 **7+ 处**:Today/Market/Portfolio/Discover/Symbol 共用)、`<SourceBadge>`/`<FreshnessBadge>`/`<ConfidenceMeter>`/`<CitationChip>`、`<DataTable>`、`<Reveal>`(进场动效 **74 处**)。
- **organisms**:`<IndexStrip>`、`<SuperChart>`、`<AlertRail>`、`<DecisionCard>`、各页 section。
**任一组件改一次,所有用到的页同时变**——这才是"省得回来重构"的关键。

## 3. 数据层架构(全新最优,greenfield)
- **api client**:薄 typed 封装 `api.get<T>/post<T>(path, params)`;Vite `/api` 代理 → `127.0.0.1:8000`;统一解后端 `ApiEnvelope`/list 信封(`{rows/items,total,limit,offset}`)。
- **zod 边界全覆盖**:每个端点响应**都过 zod `safeParse` + 容错回退**(DM-3 后端 shape 已稳定,字段 shape 见契约快照 Part B);schema 按域放 `api/schemas/`。失败降级标注、不抛崩。
- **React Query**:按域 typed hooks(`useXxx`),`refetchIntervalInBackground:false`。
- **报价中心(沿用证明有效的模式)**:`/quote/realtime` **单一批量轮询** + `useQuote/useQuotes` 扇出;**禁页面各自固定轮询**。
- **五态**:每个数据块表达 loading / empty / error / stale / partial(封 `DataBlock`/state helper)。
- **provenance**:每块挂 `SourceBadge`(人话来源,**禁渲染原始端点路径**,端点只进 title)+ `FreshnessBadge`(新鲜度时间);**AI 结论必挂 `ConfidenceMeter` + `CitationChip`**,无引用不渲染断言、无置信度显"未知"不伪造百分比。
- **`<Num>` 数字原语**:mono + `tabular-nums`,`kind=price/pct/...`,`pct` 必带 `pctMode`,涨跌 `tone="auto"` 走红涨绿跌,null→破折号,**不截断**、title 全精度。

## 4. 接后端(照契约快照建)
- **唯一接口真相**:`docs/backend/FE-HANDOFF-026-contract-snapshot.md`——130 端点 `METHOD path → Type` + 16 zod 端点**字段级 shape(可空/枚举/嵌套)**。新 api 层照它建 schema + hook。
- 跨端缺口/字段不符 → 回提 `docs/backend/FRONTEND_BACKEND_HANDOFF.md` 新 `FE-HANDOFF-*`,**绝不前端伪造/迁就**。
- 后端已 DM-3 typed(response_model/responses=),wire 字节稳定;前端 zod 对齐快照字段即可。

## 5. IA(新设计 · 单一真相源)
今日 `/` · 个股 `/s/:code` · **决策中心 `/decision`(新增)** · 组合 `/portfolio` · 发现 `/discover` · 市场 `/market` · 研究中心 `/lab`(原研究台)· 运维 `/ops`(齿轮入口)。
待执行决策/到价/复盘收口 决策中心;持仓/风险/估值收口 组合;新闻/榜单/资金/事件收口 市场;找机会收口 发现;研究/研报/量化收口 研究中心;运维收口 Ops;**Today 以摘要 + 跳转为主,例外两块完整数据 = 自选盯盘密表 + 板块热力**(设计稿确含·PAGESPEC §1 为准;原「零完整表」表述废止·F-P3-01 矛盾修正 2026-07-16)。页面规格见 `docs/frontend/PAGESPEC.md`。

## 6. 质量门 + 文件纪律
- 每任务:`lint` + `build` + `test`(纯函数/model/helper 必 Vitest)全绿;关键页视觉快照(Ladle + Playwright)。
- **活跃主文件 <300 行**;复杂页拆局部组件/hook/adapter/schema。
- code/docs 分开提交;改动同步对应固定文档。

## 7. 禁忌(踩了打回)
1. **直接搬 `.dc.html`/`{{}}` 当生产**——它是设计稿,必须重建为 React。
2. **mock/伪造数据、假五态、假来源、假置信度**——数据只来自真端点,缺就诚实显缺口。
3. **硬编码涨跌方向 / raw hex 散落**——走语义 token。
4. **引第二套图库 / recharts**——图表只走 lightweight-charts。
5. **页面各自轮询报价**——走报价中心。
6. **绕过 zod 用 `as T` 猜 shape**——边界过 zod。

## 8. 工作流(分支纪律,照后端 `AGENTS.md`)
- **一任务一分支**:`claude/<task-slug>`,有依赖就栈在上一分支(同后端 `claude/dm3-*`/`claude/consolidate-*`)。**一任务一 commit**;不顺手改别的模块,范围外问题写 `FRONTEND_TODO` 等架构师排期。
- **测试绿才算完成**:`npm run lint && npm run build && npm run test`(纯函数/model/helper 必 Vitest;视觉变更走 Ladle + Playwright 快照,纳入 DoD)。
- **停分支 + 终审回报**:实现完**停在分支别自合**,回报证据表(DoD:测试绿、契约对齐快照、范围纪律、五态/provenance/不伪造、`<Num>`、`<300` 行、关键页截图);**回报证据(含截图路径)报给架构师、由架构师落进计划「执行记录」段**(实现方只报结果、不写 docs);架构师逐条 review。
- **独立 worktree + docs 先行(防拿旧 docs 开工,P0 教训)**:前端用**固定 worktree 目录 `a-stock-frontend`**(像后端 `a-stock-codex`,**建一次复用、不每任务新建**),每任务在里面 `git checkout -b <分支>` 切分支 + `git rebase master`,不在主树干;架构师 docs **先行提交 master**:① 派活注明「从 master HEAD(docs 已含 commit X)开 worktree」,你 `git rebase master` 拿最新、读自己 worktree 的 docs 即可;② 在途架构师标「⚠️ docs 已更新」就 `git rebase master` 同步;③ 合并 = 活完门禁绿 → 复审 PASS → `git rebase master` → ff `master`,**docs 已在 master、你不提交 docs**。提交范围守下条;计划文档只往「执行记录」段追加(含证据/截图回填),不碰导航 + 架构师裁定块。
- **code/docs 分开提交**;改前端**别碰 `src/`(后端)**;跨端走 `docs/backend/FRONTEND_BACKEND_HANDOFF.md` 的 `FE-HANDOFF-*`,绝不前端伪造/迁就。
- **提交范围铁律(只动自己的前端)**:**禁 `git add -A` / `git add .`**——永远只 `git add` 你这次任务明确改的**前端路径**(`web/` + 你被指派的 `docs/frontend/` 文件)。**绝不提交**:后端 `src/`、`web-next/`(设计参考,留着)、**架构师的 docs**(`docs/frontend/*` + `FE-HANDOFF-*` 由架构师**先行独立提交 master**,你别碰、别 add)、以及任何与本任务无关的脏文件(如 `docs/plans/*`)。提交前 `git status` 看清,提交后 `git show --stat` 核**只含你该改的前端文件**,有杂的撤掉重来。
- 挂载/git 视图可能 desync——以**真实文件 + 测试真跑绿**为准。
- 链路:设计真相 `web-next` → 架构师出 PAGESPEC/设计系统规格 + 派活 → **分支**实现(对契约 + 守铁律)→ 终审回报 → 架构师 review → **ff 合并 master**。细节问题当场决策写进固定文档。

## 9. 固定文档(默认 append、不新建)
本指南 / `FRONTEND_TECHNICAL`(设计系统+架构) / `docs/frontend/PAGESPEC.md`(页面规格) / `FRONTEND_TODO` / `FRONTEND_BUGS` / `docs/backend/FRONTEND_BACKEND_HANDOFF.md`(跨端契约,含 FE-HANDOFF-026 快照)。历史去 git log / CHANGELOG。
