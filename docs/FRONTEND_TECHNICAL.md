# Frontend Technical(灵机终端 · 新前端)

> 前端设计系统与架构的单一真相。适用:新前端(React 18 + Vite + TypeScript + Tailwind)。
> 设计真相:`web-next/投研终端-重构.dc.html`(Claude Design 稿,只搬设计不搬 `.dc.html`/`{{}}` 格式)。开发守则见 `FRONTEND_DEV_GUIDE.md`;接口契约:K-1~K-5 终态以 `../backend/CONTRACT-FINAL.md` 为准,全量端点地图见 `../backend/FE-HANDOFF-026-contract-snapshot.md`。
> 创建:2026-06-24(浅色重写)。旧暗色 web/ 与其文档已退役(史见 git log)。**暗主题 token 映射表已补(2026-07-09·见 §2.6)**:三层机制 + 完整 token 清单 + 暗版落地现状。2026-07-21 用户明确激活暗主题，进入 `FE-DARK-THEME-022A/B`；交付前仍保持浅色默认，禁止把仅 lifecycle+cyan 的先行映射误称全站暗态。值以 `web/src/styles/tokens.css` 为单一真相。

## 1. 产品定位
A 股智能投研终端,服务投研/交易/组合/运维。界面 **浅色优先、Apple-clean、桌面优先、信息密集但有秩序**,忠实表达后端真实能力。核心:结论先行证据随后;每块可追溯;AI 结论带置信度+引用;A 股语义不混淆(红涨绿跌);不用假数据/假能力掩盖后端缺口;每个入口对应明确任务。

## 2. 设计系统(浅色,token 来自 web-next)

### 2.1 表面 / 层级
| token | 值 | 用 |
| --- | --- | --- |
| 页面底 | `#f5f5f7` | body 背景 |
| 卡片 | `#fff` + `border 1px rgba(0,0,0,0.07)` + `radius 16` | 标准内容卡 |
| 高亮卡(深色焦点) | `#0a0e14`(hover `#0e131c`) | 指数条 / 市场带 / 关键 CTA |
| 下沉 | `#fafafa` | 表头 / 内嵌区 |
| 分隔线 | `rgba(0,0,0,0.05~0.12)` 极细 | 行/区分隔,少围框 |

分组优先**底色升一档 + 极细线**,不是每块围一圈边框。

### 2.2 文字层级
主 `#1d1d1f` → 次 `#6e6e73` → 弱(标签/来源/时间)`#6d6d71`(FE-QA-FIX-BATCH2 F3:自 `#86868b` 加深至 AA 4.5:1);深色卡上用 `#fff`/`rgba(255,255,255,.x)`。**注记(批2 裁定②)**:AA 数学约束下弱灰 `--text-meta` 收敛到与次 `--secondary` 近同档深度,**meta/secondary 层级区分自此靠字号/字重、非明度**——新码勿以「更浅」表达 meta 弱化,用更小字号/降权重。

### 2.3 涨跌色(红涨绿跌,铁律)
**涨/正 = 红 `#e8403a`;跌/负 = 绿 `#0a9d5a`**(统一一个绿,弃 `#1aaf5d`)。走语义 token(`--bull`/`--bear`),**禁组件内硬编码方向 / 散落 raw hex**。

**涨跌色双 token(FE-QA-FIX-BATCH2 F3 裁定 A,铁律)**:小字号文本(<24px 常规 / <18.66px 粗,WCAG large 线以下)一律 `--bull-text`/`--bear-text`(`#d51f19`/`#087d48`,AA 4.5:1);图形填充(K线/条/徽标底/迷你图)与大字号数字(≥24px/≥18.66px 粗,按图形 3:1)留 `--bull`/`--bear` 签名色。新码按字号线选 token,勿混用。落地脊柱:`<Num>` 默认 emit `text-bull-text`/`text-bear-text`,大字号/深底(bg-dark 卡,-text 在深底不达标而签名色 ≥4.8)传 `sig` 走鲜签名色;StatCell value 主数(text-2xl)带涨跌 tone 必配 `sig`。

**判断维度色红线(签名复评 2026-07-11·红涨绿跌语义空间不许稀释·2026-07-11 泛化含风险)**:**一切判断/评级维度(估值/风险/评分 favorability)禁用涨跌色系(`--bull`/`--bear`/`-text`/`tone=auto`)**——绿在本产品语义 = 跌/低,「偏贵渲绿」「低风险渲绿」都是拿红涨绿跌的语义空间去表 favorability,自相矛盾。裁定:判断维度走**独立状态语义**——**警示/偏贵/高风险 = amber(`--warn`)· 中性/合理 = `--text-secondary`· favorable/低估/低风险 = 中性蓝(`--info`)或不上色**;`PE-TTM`/`PB`/`锚偏离`/`偏贵·合理·低估`/`风险 grade` 一律不用涨跌色。**涨跌色只留给价格方向**(现价/涨跌额/涨跌幅/盈亏)。落地:`NumTone`/`BadgeTone`/`MeterTone` 有 `warn`/`info` 状态档;`valuationTone`/`pctileTone`(已收编 `evidence/util`)+ `riskTone`/`riskBadgeTone`(`lib/riskTone`)全走状态档、永不返 bull/bear/auto。
- **边界(2026-07-11 裁定)**:红线打的是 **favorability/评级判断**(偏贵/风险高低——「绿=好」是误导)。**中性 ±方向量**(主动暴露超配/低配、因子暴露、主动权重差、盈亏)**保留 ± 涨跌色作符号/方向编码**(同涨跌额族·非好坏判断),合法不脱色。判据一句话:该色表**方向/符号** = 保留;表**好坏/评级** = 脱涨跌色走状态档。

### 2.4 状态 / 品牌
实时 `#0e7490`(深色卡亮版 `#38d5ff`、muted `#cffafe`)|品牌/可点 `#3551d1`(hover `#3f5ee0`)|info `#3aa0ff`|raw 青 `--cyan #0891b2`(暗 `#22d3ee`,FE-4 D-8 新增,仅 VERIFIED 语义引用)。**除涨跌/状态/可点外零彩色**;禁渐变/glow/粒子/玻璃拟态。

**生命周期徽标 token(FE-4 D-8,semantic 6 态)**:`--badge-lifecycle-candidate 中性灰(=text-secondary)/verifying 信息蓝(=info)/verified 青(=cyan)/decided 品牌色(=brand)/holding 琥珀(=warn)/archived 弱灰(=text-meta)`;暗主题在 `[data-theme="dark"]` 各自映射亮版(tokens.css 文末块),组件零改动;Tailwind 桥 `text/bg-lifecycle-*`;**唯一消费件 `components/data/LifecycleBadge`(一处定义三页复用),页面禁 raw hex、禁自摆 stage 颜色**。

### 2.5 间距 / 形状 / 排版 / 密度
- 间距阶 `--sp-1..8 = 4/8/12/16/20/24/32/40`,严格用阶值,禁随手 px。
- 圆角:卡 16 / 按钮 10 / chip 6 / 状态点 2~50%。
- 排版:界面 system sans;**一切数字(价格/涨跌/金额/代码/时间)等宽 + `tabular-nums`、右对齐、不截断**;每块一个主角数字,其余阶梯下沉。
- **数字缩写口径(签名复评 2026-07-11·「数值基准线全站统一」)**:**货币精确类(总资产/可用现金/持仓市值/盈亏/成交价)一律全值 tabular,不缩写**;**万/亿缩写只用于量级类(成交量/热度/总市值/换手额)**。**禁**同一条带混用(如 hero「总资产 1.01万」与「可用现金 7,969.01」并列)。范本:移动个股页 `522.13万`/`15063.23亿`(量级类)。规则写死进 `<Num>`(缩写由 `kind` 决定:货币精确 kind 不缩写、量级 kind 缩写)。
- compact 密度:控件高 ~34px,表行紧凑高频扫描。

### 2.6 暗主题 token 映射(机制 + 现状·单一真相 `web/src/styles/tokens.css`)

**token 三层**:① raw palette + ② semantic token(`:root`·`tokens.css`)→ ③ Tailwind theme 映射(`tailwind.config.js` 桥成工具类)。**暗主题机制**:`[data-theme="dark"]` 覆盖同名 semantic 变量、**组件与页面零改动**。

**现状(诚实·审计需知)**:浅色 `:root` 全量定义，当前运行态仍默认固定 light，暗主题块**只落生命周期段 + `--cyan`**(FE-4 D-8 先行)。产品已于 2026-07-21 明确激活，实施归 `FE-DARK-THEME-022A/B`：完成完整 token、首屏/持久化/系统策略、设置开关与九页视觉前，不得在 token 未全时单独打开开关或宣称已交付。默认仍保留浅色；暗态与 system 由用户显式选择。

| 语义 token | 浅色 `:root` | 暗色 `[data-theme=dark]` | 用途 |
|---|---|---|---|
| **表面/层级** | | | |
| `--bg-page` | `#f5f5f7` | 🅿️ 待补 | body 背景 |
| `--bg-card` | `#ffffff` | 🅿️ | 标准内容卡 |
| `--bg-sunken` | `#fafafa` | 🅿️ | 表头/内嵌区 |
| `--bg-dark` / `-hover` | `#0a0e14` / `#0e131c` | 🅿️(深底本身·暗下语义反转待定) | 高亮深色焦点卡 |
| `--border-card` / `-hairline` | `rgba(0,0,0,.07)` / `.08` | 🅿️ | 卡框/极细线 |
| `--bg-frost` | `rgba(245,245,247,.78)` | 🅿️ | 顶栏磨砂 |
| **文字层级** | | | |
| `--text-primary` | `#1d1d1f` | 🅿️ | 主 |
| `--text-secondary` | `#6e6e73` | 🅿️ | 次 |
| `--text-meta` | `#6d6d71` | 🅿️ | 弱(标签/来源/时间;F3 自 `#86868b` 加深至 AA,层级区分靠字号) |
| `--text-on-dark` / `-2` / `-3` | `#fff` / `.72` / `.55` | 共用(本就深底文字) | 深色卡上文字 |
| **涨跌(红涨绿跌·铁律·方向暗下不变)** | | | |
| `--bull` | `#e8403a` | 🅿️(深底亮版待定) | 涨/正=红(签名色:填充+大字号) |
| `--bear` | `#0a9d5a` | 🅿️ | 跌/负=绿(签名色:填充+大字号) |
| `--bull-text` | `#d51f19` | 🅿️(深底禁用,深底走签名色) | 涨 小字号文本(AA 4.5:1,F3) |
| `--bear-text` | `#087d48` | 🅿️(同上) | 跌 小字号文本(AA 4.5:1,F3) |
| `--surface-bull/-bear/-error/-warn` | rgba .1/.1/.07/.1 | 🅿️ | 弱底(热力/态) |
| **状态/品牌** | | | |
| `--live` / `-bright` / `-muted` | `#0e7490` / `#38d5ff` / `#cffafe` | 共用(bright/muted 已深底版) | 实时 |
| `--brand` / `-hover` | `#3551d1` / `#3f5ee0` | 🅿️(深底不可读·参 decided 亮蓝紫 `#7a93ff`) | 品牌/可点 |
| `--info` | `#3aa0ff` | 🅿️ | info |
| `--warn` | `#c2710c` | 🅿️ | 警示/口径(琥珀) |
| `--cyan` | `#0891b2` | **`#22d3ee`** ✅ | raw 青(VERIFIED) |
| `--scrim` / `--skeleton` | `rgba(10,14,20,.45)` / `#e6ebf2` | 🅿️ | 遮罩/骨架 |
| **生命周期徽标(FE-4 D-8·semantic 6 态·已落暗版)** | | | |
| `--badge-lifecycle-candidate` | `var(--text-secondary)` | **`#a1a1a6`** ✅ | 候选·中性灰 |
| `--badge-lifecycle-verifying` | `var(--info)` | **`#5cb3ff`** ✅ | 验证中·信息蓝 |
| `--badge-lifecycle-verified` | `var(--cyan)` | **`var(--cyan)`=`#22d3ee`** ✅ | 已验证·青 |
| `--badge-lifecycle-decided` | `var(--brand)` | **`#7a93ff`** ✅(品牌深蓝深底不可读→亮蓝紫) | 已决策·品牌 |
| `--badge-lifecycle-holding` | `var(--warn)` | **`#f0a24a`** ✅ | 持仓·琥珀 |
| `--badge-lifecycle-archived` | `var(--text-meta)` | **`#7d7d82`** ✅ | 已归档·弱灰 |

**唯一消费件** `components/data/LifecycleBadge`(一处定义三页复用·Tailwind 桥 `text/bg-lifecycle-*`);页面禁 raw hex、禁自摆 stage 颜色。间距/圆角/排版 token 见 §2.5(无暗版差异)。

## 3. 信息架构(新设计 IA · 单一真相源)
今日 `/` · 个股 `/s/:code` · **决策中心 `/decision`** · 组合 `/portfolio` · 发现 `/discover` · 市场 `/market` · 研究中心 `/lab`(原研究台/Studio) · 个人设置 `/settings`(顶栏齿轮入口) · 运维 `/ops`(ADMIN-only)。
**待执行决策/到价触发/决策复盘收口 决策中心**;持仓/风险/估值/归因收口 **组合**;新闻/榜单/资金/事件收口 **市场**;找机会/选股收口 **发现**;研究运行/研报/量化验证收口 **研究中心**;个人 LLM Profile/登录会话收口 **设置**;系统数据源/同步/审计收口 **Ops**;**Today 以摘要/跳转为主**(但设计稿含自选盯盘密表 + 板块热力两块完整数据,非"零表")。页面规格驱动:`./PAGESPEC.md`。

## 4. 前端架构
- React 18 + Vite + TS + Tailwind(设计 token 进 Tailwind theme / CSS 变量,**禁页面散落 raw hex**)。
- AppShell:**单条 Apple 磨砂顶栏(横向导航 tabs + ⌘K + 齿轮 + 头像),无左导航**;齿轮进入所有认证用户可达的个人设置，ADMIN 另有可发现的运维入口；内容 `max-width:1320px` 居中;页级 header 因页而异(今日有 `Today/Hero`、市场为 `mkTabs` 行、个股无独立 header)。lazy route + 鉴权 + 预加载。**响应式(FE-QA-FIX-BATCH3 F1)**:移动断点取 **`lg`=1024**(非 md=768)——桌面顶栏布局实测 ~980px 宽,断在 md 会留 768–1024 平板横向溢出尾巴;`lg` 以下顶栏收为「logo + 当前页名 + 搜索图标 + 头像 + 菜单」,主导航 + 设置入口进 `MobileNav`，运维入口仅对 ADMIN 显示(Radix Dialog 右侧抽屉·scrim/焦点圈/Esc·选中即关)。
- **数据层(全新最优)**:
  - typed `api.get<T>/post<T>(path,params)`,Vite `/api`→`127.0.0.1:8000`,统一解 `ApiEnvelope`/list 信封。
  - **zod 边界全端点**:响应过 `safeParse` + 容错回退,schema 按域放 `api/schemas/`(字段 shape 照契约快照 Part B)。
  - **铁律 · 装饰字段类型漂移禁放倒承重数据(FE-QUALITY 第一轮·5 假绿同源)**:整对象 `parseOr` 时,一个装饰/次要字段(如 `source.notes`、`cron_weekdays`、`related_industries`、`today_pnl_coverage`)真值类型与 schema 不符,会**让整个对象 parse 失败 → parseOr 退空 fallback → 承重数据(曲线/新闻列表/调度项/账户)整段消失**。防治两条:①**承重字段逐点容错**——列表用 `z.array(item.catch(null)).transform(filter 非空)`(单项坏不牵连全表)、装饰字段给 `.catch(null)`/`.nullish()` 或 `union([真型, 旧型]).transform` 容漂移(半/全角逗号串→数组等),**绝不让装饰字段的严格校验放倒承重体**;②见 MSW 铁律。
  - **铁律 · MSW fixture 必镜像真后端真值(同上 5 假绿的另一半病根)**:fixture 若不照真后端真 shape 写,就会**掩盖炸点、制造假绿**(真核才炸)。凡改/加 schema,fixture 必按真接口实测值镜像(字段缺失、数组 vs 串、大小写枚举、对象 vs 标量都要对);validate-before-build——承重修法压在真 shape 假设上的,先探真接口再动 schema。
  - React Query typed hooks 按域;`refetchIntervalInBackground:false`。
  - **单一上海市场边界源（FE-AUDIT-016A）**：AppShell/Today/QuoteCenter/日期敏感 query 共用同一外部 store，只以一个“下一语义边界” timeout 发布上海 00:00、09:15、09:30、11:30、13:00、15:00；hidden 清 timer，visible 合并校时一次，不回放错过边界，不给每组件/每行各建 timer。日期敏感白名单在边界只把 inactive 标 stale、active 每 key 至多重取一次，禁止全局 refetch。顶栏秒显是独立展示层，仅在 document visible 且实际 `md` 可见时保留一个 interval；CSS 隐藏时继续运行也属缺陷。
  - **报价中心**:`/quote/realtime` 单一批量轮询 + `useQuote/useQuotes` 扇出,禁页面独立轮询。**报价真态(2026-07-20)**:后端 `status` 只判报价有效性；`OK+有限正价` 可展示，但 live/pulse 还必须满足上海 session 可实时且 `quote_time` 落当前日期/当前竞价或连续交易窗口。午休旧窗口、收盘、周末、旧日/未来/坏/缺时间保留冻结价但显“最新价/收盘价” neutral，禁冒充仍在更新；`SUSPENDED`=停牌冻结价、`NOT_FOUND`=暂无行情、`ERROR:*`/未知=异常/未知且不 pulse。store 变更比较必须含 `status/quote_time`。当前 realtime route 固定腾讯服务，来源文案写“腾讯行情·约 5 秒刷新”(轮询频率非延迟)，禁再写 Tushare/~3s。
- 单页主文件 <300 行,复杂页拆局部组件/hook/adapter/schema。
- **组件边界（TH-6 / FE-TH6-019）**：生产 `*.tsx` 中 PascalCase function declaration 或 arrow/function variable declaration，按声明起始行至函数体结束行闭区间计算，单个组件应 `≤80` 行；测试/story 排除。019 收口后，新建或修改组件以此作 review 门；提取出的 hook/helper 同样应保持 `≤80`，禁止只把原代码搬入长普通函数规避。拆分必须保持 DOM、状态 owner、hook 生命周期、请求/cache/timer/listener/Abort 与视觉语义不变，且不得引入无业务名碎片或跨域万能组件。

## 5. 核心组件策略
- 图表:统一 `SuperChart`(`lightweight-charts`),处理空态/来源/新鲜度/红涨绿跌;**禁 recharts/第二套图库**。分时:中性价格线 + 均价线 + 昨收基线 + 量柱 + 09:30–15:00 轴。
- 长表:虚拟化 `DataTable`,表头/列宽/数字右对齐/排序/五态一致。
- 数字:`<Num>`(mono tabular-nums,`kind`,`pct` 必带 `pctMode`,涨跌 `tone="auto"`,null→破折号,不截断,title 全精度)。
- 可信:`SourceBadge`(人话来源,**禁渲染原始端点路径**,端点只进 title)/`FreshnessBadge`/`ConfidenceMeter`/`CitationChip`。
- `PageHeader 无装饰`原则:页标题靠导航 + `sr-only h1`,操作入口入业务工具行。
- 五态封 `DataBlock`/state helper:loading/empty/error/stale/partial。
- 量表:`Meter`(`ui/`,FE-QA-PRIMITIVES P0-1)三形态——fill 单向填充 / diverging 中线双向发散(基准线清晰,签名)/ segments 同轨多段;tone 走语义(bull/bear/brand/info/neutral),动态色走 `fillStyle` token var;`value=null` 只渲空轨不伪造。
- 表单:`Input`/`Select`/`Textarea` 三尺寸(sm 密表 / md 标准 / lg 登录 46px)+ `Field`(label+control+错误位,错误色=bull);变体经 className 覆盖(cn=twMerge),暗卡 `border-0 bg-dark-hover`。
- **review 红线(FE-QA-PRIMITIVES):`ui/` 目录里有的禁手搓**——新代码出现手写 `width:${x}%` 条/环、内联 input 类串、本地 Field 副本即打回;确需新形态先扩原语再消费。

## 6. 组件库边界
白名单:shadcn/ui 基础、Radix 原语、cmdk、TanStack Table、`lightweight-charts`、React Hook Form + zod、visx/d3 原语(非时序)、`@tailwindcss/container-queries`、date-fns。
黑名单:MUI/AntD/Chakra/Mantine/Tremor、`recharts`/第二套图库、`react-bits`、aurora/particles/glow/噪声背景、`.dc.html` 的 `{{}}` 运行时。

## 7. 数据可信约定
每数据块:来源(`SourceBadge`,人话名)+ 新鲜度(`FreshnessBadge`/stale/partial)+ 五态 + 缺口诚实说明(后端不支持/数据不足直说,不造能力)。
**时间 provenance**：交易日/报告日/行情 as-of 与新闻 cutoff 按服务端字段原义显示；有时刻语义的盘前字段固定转换到 `Asia/Shanghai`，不得随浏览器本地时区漂移。装饰时间逐字段严格解析，坏值显“时间异常/—”且 raw 不进 DOM，但不得让正文、引用等承重数据整包退空。
每 AI 结论:置信度(`ConfidenceMeter`)+ 引用(`CitationChip`/报告来源);无引用不渲染断言,无法解析置信度显"未知"不伪造百分比。
**外部 URL 单一安全原语（FE-FUNC-AUDIT-016）**：所有 Markdown、Citation、新闻与 evidence 导航必须先过共享 URL 裁决，只允许无 credentials 的 `http/https` 与单斜杠同源站内路径；协议相对、控制字符/反斜杠、坏/超长 URL 及 `javascript/data/file/blob` 一律局部降为不可点文本。外链固定 `target="_blank" rel="noopener noreferrer"`，页面不得手写 `window.open` 绕过裁决。`CitationChip` 只有三态：明确 locator=button、安全 URL=anchor、两者皆无=静态 chip；禁止无动作假按钮或回退其他引用/行 URL。
**用户公开错误默认拒绝（FE-FUNC-AUDIT-016）**：API `detail`、provider/degrade `error/reason` 与未知 metrics 均视为不可信，不得逐字进入 DOM/title/aria/toast/console/storage/cache；用户层只显示由结构化状态/code/stage 推导的固定中文摘要及严格格式安全 reference。技术详情采用正向公共字段 allowlist，未知字段不展示；前端隐藏只属防御层，Network 投影泄漏必须另走后端 handoff，禁止宣称全链已安全。
**行业资金流来源徽标(FE-HANDOFF-048)**:`source_quality=live`→「东财实时」(或无标) / `degraded_semantics`→「备用源·口径近似」 / `stale_cache`→「缓存数据 · <fetched_at 相对时刻>」(新鲜度不可隐藏) / `unavailable`→空态。**口径红线**:`source_quality!=live` 时 `main_net_amt` 非东财主力净额同口径,`main_net_pct` 备胎径恒为 null——前端只显「—」,禁填 0、禁本地推算。
**禁前端 mock/伪造数据/假五态;数据只来自真端点(契约快照),缺口走 `FE-HANDOFF-*` 回提后端。**

## 8. 质量门禁
`npm run lint` + `npm run build` + `npm run test`(纯函数/model 必 Vitest);关键页 Ladle stories + Playwright 视觉快照;无假数据/假入口/raw hex 扩散/超 300 行主文件/recharts。分支纪律 + 终审回报见 `FRONTEND_DEV_GUIDE.md` §8。
- **测试断言红线(2026-07-16·三次复现沉淀)**:含括号/中文标点的文案断言一律**精确字符串**(`getByText("行情截至 2026-07-15(上一交易日)")`),**禁用正则**——半角 `(` 在正则里是捕获组元字符,`getByText(/…(…)…/)` 静默不匹配,047 车、F101 车、超时文案各踩一次。JSX 多 text node 打断 getByText 时改模板字符串单节点,不改断言为正则。

## 9. 相关文档
入口 `./README.md` · 开发守则 `./FRONTEND_DEV_GUIDE.md` · 页面规格 `./PAGESPEC.md` · 待办 `./FRONTEND_TODO.md` · bug `./FRONTEND_BUGS.md` · 跨端契约 `../backend/FRONTEND_BACKEND_HANDOFF.md`(+ `FE-HANDOFF-026-contract-snapshot.md` 接口地图)。
