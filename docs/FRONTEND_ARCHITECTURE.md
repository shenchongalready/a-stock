# 前端架构总图(灵机终端 · 新前端)

> 开工前的完整蓝图:结构 + 跨切面架构 + 五态设计规格 + MVP 切分。配 `FRONTEND_DEV_GUIDE`(守则)、`FRONTEND_TECHNICAL`(设计系统)、`PAGESPEC`(页面)、`FE-HANDOFF-026 快照`(接口)。创建 2026-06-24。

## 0. MVP 切分(v1 先打通闭环)
**v1 = 今日 + 个股 + 市场**(最高频、最验证"接后端 + 设计对味")+ AppShell + 共享层 + 数据层。
v2:决策中心 + 组合 + 研究中心。v3:发现 + 运维。
每阶段一闭环(可真机接后端跑),不憋大爆炸。

## 1. 项目结构(features/ 保留)
```
web/src/
  app/         AppShell · 路由 · Providers(Query/Auth/Theme/Quote/ErrorBoundary)
  pages/       8 页(纯组合:拼 organisms + 接 hook,零样式零取数)
  features/    各业务域 organisms + 专属 hook(today/symbol/market/decision/portfolio/discover/lab/ops)
  components/  共享库:ui/(atoms)· data/(molecules)· charts/(SuperChart)
  api/         client.ts · schemas/(zod 按域)· hooks/(RQ 按域)· quote-center.tsx · msw/(契约 mock)
  lib/         format(数字/时间单一真相)· cn · constants · session(09:30-15:00)
  state/       Zustand(ui/theme/选中上下文)
  styles/      tokens.css(CSS 变量)+ tailwind 桥接
```
**依赖单向向下**:`pages → features → components → lib`;`components/ui` 零业务依赖;**禁反向/跨页 import**。

## 2. 数据层(全新最优)
- `api.get/post<T>` typed + 解 `ApiEnvelope`/list 信封;`/api`→8000。
- **zod 唯一真相**:schema 照快照手写 → `z.infer` 出 TS 类型(不手写两套漂移);全端点 `safeParse` + 容错回退。
- React Query typed hooks 按域;`staleTime` 分档(行情 5–15s、研报/分析分钟级、运维更长)。
- **报价中心**:`/quote/realtime` 单轮询 + `useQuote(code)` 精准扇出(只重渲订阅小组件,禁整页重渲);**交易时段感知**(收盘/午休停轮,见 `lib/session`)。
- **动作层(mutation)**:决策中心/到价/评估等写操作走 RQ mutation + 乐观更新 + `invalidate` 副作用刷新;失败回滚 + toast。
- **契约测试**:`api/msw/` 用快照 shape 出 fixture → 后端没起也能开发/测页面 + 防 zod 漂移;CI 跑。

## 3. 状态 / 路由 / 鉴权 / 权限
- **客户端态**:Zustand(主题、⌘K、弹窗、选中账户/组合);**URL 即状态**(账户/标的/tab 进 query,可分享、后退可用)。
- **路由**:8 页 lazy code-split;`SuperChart`/重图表/⌘K 也 lazy;每路由套 ErrorBoundary。
- **鉴权**:AuthProvider(`/auth/status`/`me`)+ 路由守卫 + **api 401 拦截 → 登录页**;login 页(设计稿 isLogin)。
- **权限**:Ops 等 admin-only 用 `evaluation_status`/角色门控,普通用户显权限说明不可用态(减 403 噪声);**新用户/空组织首跑**:无账户/持仓时显引导 CTA(设计稿没画,见 §8 五态)。

## 4. 错误 / 韧性
全局 + 每路由 ErrorBoundary;api 错误归一(后端 `{"detail":...}` 契约)→ 友好态 + retry;离线/超时态;**单块失败不拖垮整页**(每块独立五态)。

## 5. 主题 / 格式化
- **主题基建**:token 走 CSS 变量 + Tailwind theme 桥接(`bg-card`/`text-meta`/`p-sp-3`/`text-bull`);浅色默认,**将来要暗色=改一处变量**,不重写。
- **格式化单一真相** `lib/format`:`price/pct/largeNumber(万/亿)/relativeTime/code`;`<Num>` 内部也调它,**全站数字/时间不各写各的**。

## 6. 性能(量化预算)
- 路由级 code-split;按域拆 chunk,**不全量 import 130 端点 hook**。
- `keepPreviousData` + `<DataBlock>` 局部骨架,**禁整页 loading**;长表虚拟化;行级 `memo`。
- **预算**:首屏 JS gzip < ~250KB、FCP < 1.5s、交互 TTI < 2.5s(本地后端);轮询预算:报价单源、其余按 staleTime。
- 字体:数字等宽子集化 + `font-display:swap`。

## 7. AI 输出 / 图表(别低估)
- **AI 渲染规格**(`VerdictReport`):九段研判折叠 + 锚点、**引用定位**(点引用跳证据)、降级报告顶部横幅(`missing_sections`)、`ConfidenceMeter`+`CitationChip`、markdown 走 react-markdown **XSS 净化**;无引用不渲染断言、无置信度显"未知"。
- **图表 taxonomy**(全走 `SuperChart`/lightweight-charts,禁 recharts):分时(价格线+均价+昨收基线+量柱)/ 日周月 K + MA/MACD/RSI / 因子 IC 时序 / 回测净值+买卖点 / 组合归因(条形,非时序可用 visx/d3 原语)。lightweight-charts 做不了的(如归因条形)用 visx/d3,**不引第二套图库**。

## 8. 五态 / 边缘态设计规格(设计稿的盲点 —— 必须统一)
`.dc.html` 只画了理想态。以下由设计系统统一,**禁各页自由发挥**:
- **loading**:`<DataBlock>` 骨架(占位灰 `#e6ebf2` 脉冲),不整页转圈、不抖动。
- **empty**:居中弱色文案 + 可选 CTA(如"还没建账户 → 去添加");区分"无数据"vs"待生成"。
- **error**:红 `#e8403a` 弱底 + 重试;不暴露原始报错。
- **stale**:`FreshnessBadge` 标"可能滞后",数据仍显(保留上次)。
- **partial**:横幅"部分可用 / 基于部分数据";降级 AI 报告标"降级·N 段缺口"。
- **边缘数字**:超长(千分位 + `tabular-nums` 不截断、title 全精度)、负/null(破折号)、停牌/涨跌停/ST/一字板专门态。

## 9. 测试 / CI / 安全 / 治理
- **测试**:Vitest(纯函数/model/hook)+ Ladle(组件目录)+ Playwright(视觉快照)+ MSW(契约)。
- **CI**:PR 上 `lint + build + test + 视觉快照`,挡回归;自定 eslint 强制铁律(禁内联 style/raw hex/`as T` 绕 zod/num 截断/recharts、主文件 >300 行告警)。
- **安全**:markdown XSS 净化;token 存 httpOnly cookie(不放 localStorage);FE 无密钥;引用外链 `rel=noopener`。
- **设计系统治理**:加组件过"该不该共享"review 门(防一次性组件蔓延);Ladle 当活目录兼门禁;改共享组件→视觉快照全站可验。

## 10. 待你拍 / 待后端
- **MVP 切分**(§0,v1=今日+个股+市场)——确认。
- **契约 5 缺口**:`FE-HANDOFF-027`(影子账户/归因/容量/市场宽度/对标)待后端回,v1 不依赖它们(都在 v2 组合/决策中心)。
