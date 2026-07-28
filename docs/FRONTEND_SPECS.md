# 前端详细规格(6 个跨切面 · 实现级)

> 把架构总图里 6 个跨切面规划到"dev 不用再做决策"的颗粒度。配 `FRONTEND_ARCHITECTURE.md`。创建 2026-06-24。

## ① 五态 / 边缘态设计规格
统一封 **`<DataBlock query={q}>{(data)=>…}</DataBlock>`**,五态由它出,**禁各页自由发挥**:
- **loading**:骨架(灰 `#e6ebf2` 脉冲,**形状匹配内容**、不抖动、无 layout shift);整路由首载才用大骨架,块内用块骨架,**不用转圈**。
- **empty 三分**:① 真无数据 = 居中弱色 `#86868b` 图标+文案;② 待操作 = 文案 + CTA(如"生成简报"/"运行分析");③ 空组织/新用户 = 引导(如"添加投资账户")。三者文案不同,别混。
- **error**:红弱底卡(`#e8403a` 文字 + 极弱红底)+ "读取失败" + 重试;**不暴露 stack**;`401`→登录页(全局拦截,见 ④)。
- **stale**:数据**照显**(保留上次)+ `FreshnessBadge`"可能滞后 · N 前";不挡交互。
- **partial**:横幅"部分可用";AI 降级 = "降级报告 · N 段缺口 · 基于部分数据"。
- **边缘数字**(走 `<Num>`):超长 = 千分位 + `tabular-nums` 不截断 + title 全精度;`null/NA`→"—";`0` 显 0;负数走绿(红涨绿跌)。
- **A 股特例**:停牌 = "停牌"灰标 + 价格冻结(不算 stale);涨跌停 = 触及 ±限价显"涨停/跌停" + 强调色;ST = 名称标 ST 角标;一字板 = 开=高=低=收时标注;次新/退市态。

## ③ 动作层(mutation)
- **模式**:RQ `useMutation` + `onMutate`(乐观快照)+ `onError`(回滚)+ `onSettled`(`invalidateQueries`)+ toast(**用后端真实结果**,不报乐观假成功)。
- **乐观 vs 悲观**:低风险(关注/ACK)乐观即时;**不可逆/重操作**(建决策卡、提交、发送、删除)悲观——loading + **二次确认弹窗**(对齐安全规则:send/submit/delete 前确认)。
- **防重**:pending 时禁用按钮(去重双提交)。
- **失效图(mutation → invalidate 谁)**:
  - 采纳研判→建卡 `POST /trade-plans`(引用由后端按 `source_report_id` 继承)→ invalidate `/trade-plans`、`/decision-journal`。
  - 到价 `POST /action-queue/{id}/ack|resolve` → invalidate `/action-queue`、Today 摘要。
  - 评估建议 `POST /recommendations/evaluate` → invalidate `/recommendations`、`/recommendations/stats`。
  - 推送研报 `POST /notifications/send-report` → toast 真实通道结果。
  - 关注 `POST/DELETE /watchlist` → invalidate `/watchlist`。
  - 现金流/交易录入 `POST /investment-accounts/{id}/(trades|cash-flows)` → invalidate overview/positions/cash-flows。
- **副作用**:写后**重取受影响块**(invalidate),不手改缓存伪装。

## ④ 上下文 / 鉴权 / 权限
- **全局上下文**(Zustand + URL 同步):`selectedAccountId`/`selectedPortfolioId`/当前 `symbol` → 进 URL(`?account=`/`?portfolio=`/`/s/:code`),可分享、后退可用;切换 → 更新 context + URL + **重取 scoped 查询**。
- **切换器**:账户/组合切换在页头工具行;切换不整页 loading(`keepPreviousData`)。
- **鉴权流**:`AuthProvider`(启动 `/auth/status`+`/auth/me`)→ 未登录跳 login;**api 401 拦截 → 清会话 → login**;logout `/auth/logout`。token 存 **httpOnly cookie**(不放 localStorage)。
- **权限门控**:`useAuth().role`;Ops 等 admin-only 路由守卫 + 普通用户**显权限说明不可用态**(非 403 报错);能力可用性**读后端字段**(如 `evaluation_status`),**不前端臆测**。
- **空组织首跑**:无账户→引导加账户;无持仓→空组合态;无研报→"生成简报"CTA(各 scoped 页按 ① empty 三分处理)。

## ⑤ realtime(交易时段感知)
- **`lib/session`(Asia/Shanghai)**:交易时段 9:30–11:30 / 13:00–15:00;集合竞价 9:15–9:30;午休/收盘后/非交易日 = **静默不轮询**,显"已收盘 · 收盘价"。(交易日历:先硬编周末 + 后端给节假日,缺则保守只判时段。)
- **轮询节奏**:`/quote/realtime` 单源(盘中 ~5–10s,盘后停);`/quote/intraday` 盘中 ~30–60s;日线/财务/研报 **不轮询**(按需 + 长 `staleTime`);任务/队列轮询至 `done`。
- **暂停/退避**:标签隐藏暂停(`refetchIntervalInBackground:false`);错误指数退避。
- **新鲜度策略 per 类型**:行情 stale > ~1min(盘中);日线 stale > 1 交易日;研报按 `generated_at`;`FreshnessBadge` 按各自阈值判。
- **报价中心设计**:页面**注册需要的 code** → 单一 `/quote/realtime` 批量轮询 → context store keyed by `ts_code` → `useQuote(code)`/`useQuotes(codes)` selector 订阅 → **只订阅者重渲**(禁整页)。

## ⑧ AI 输出 / 图表
- **AI 渲染(`VerdictReport`)**:九段按 `section key` 折叠(主段默认展开)+ 锚点导航;`CitationChip` 点击**定位到证据**(object_asset/news);降级报告顶横幅(`missing_sections`)+ 逐段缺口,正常报告无横幅;`ConfidenceMeter`(0–1→条+%),无法解析显"未知";markdown 走 **react-markdown + rehype-sanitize**(XSS),链接 `rel=noopener`,禁 raw HTML;显 model/`audit_id`/`generated_at`(provenance)。
- **图表 taxonomy**(`SuperChart` 统一外壳:空态/来源/新鲜度/红涨绿跌/主题 token):
  - **分时**:price 中性线 + avg 黄线 + 昨收虚线基线 + volume 分钟红绿柱 + 轴 09:30–15:00(`localization` HH:MM Shanghai)+ 十字光标读数 开/高/低/现/均/涨跌幅。
  - **日/周/月 K**:Candlestick + MA 叠加;MACD/RSI 副图(lightweight-charts pane 或下方独立图,**禁 recharts**)。
  - **因子 IC 时序**:Line + 0 基线;**回测净值**:Line(equity)+ 买卖 markers + CI 带 + Walk-Forward 分段。
  - **组合归因(条形,非时序)**:lightweight-charts 做不了 → **visx/d3 横向条形**(因子贡献,红涨绿跌),不引第二套图库。
  - 估值分位/分布:visx 小图。

## ⑨ 性能 / 治理(量化)
- **预算**:首屏 JS gzip < 250KB;各 route chunk < ~150KB;FCP < 1.5s / TTI < 2.5s(本地后端、中端机);长表 60fps;报价更新不掉帧。
- **渲染纪律**:报价中心 selector 订阅;`React.memo` StockRow/行级;`useMemo` 派生;**拆 context / Zustand selector** 防全树重渲。
- **bundle**:route lazy + SuperChart/重图 lazy;按域 import hooks(不 barrel 全量);字体数字等宽子集 + `swap`。
- **缓存**:`staleTime` 分档 + `gcTime`;`keepPreviousData`(切账户/翻页不闪)。
- **治理**:
  - **组件共享 review 门**:新组件 PR 必答"该不该共享 / 已有没有";页面专属不复用 → `features/`,通用 → `components/`;蔓延打回。
  - **Ladle 活目录**:每共享组件有 story(**含五态 variant**),视觉快照 = 改一处全站可验。
  - **eslint 硬约束**:禁内联 style / raw hex / `as T` 绕 zod / `<Num>` 截断 / recharts;主文件 >300 行告警。
  - **CI**:PR 跑 `lint+build+test+视觉快照`,红不合。
