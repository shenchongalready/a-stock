# web/ · 前端开发入口(AGENTS)

> 灵机终端**新前端**(浅色重写)。栈:React 18 + Vite + TS + Tailwind。
> **唯一守则** = `../docs/frontend/FRONTEND_DEV_GUIDE.md`(单一真相,先读全)。本文件只是入口 + 铁律速记,内容以 DEV_GUIDE 为准、不另立标准。

## 必读(按序)
1. `../docs/frontend/FRONTEND_DEV_GUIDE.md` — 守则:栈/设计系统/铁律/数据层/接后端/禁忌/分支流(**§2.5 复用铁律必背**)
2. `../docs/frontend/FRONTEND_ARCHITECTURE.md` — 项目结构总图 + MVP 切分
3. `../docs/frontend/FRONTEND_SPECS.md` — 6 跨切面实现级详规(五态/动作层/权限/realtime/AI图表/性能)
4. `../docs/frontend/FRONTEND_TECHNICAL.md` — 浅色设计系统 token 全表
5. `../docs/frontend/PAGESPEC.md` — 8 页结构规格(端点 + `.dc.html` 行号)
6. `../docs/backend/FE-HANDOFF-026-contract-snapshot.md` — 接口地图(130 端点 + zod 字段 shape,api 层照它建)
7. 设计真相:`../web-next/投研终端-重构.dc.html`(只搬设计、用 React 重建,不搬 `{{}}`)

## 铁律速记(违反即打回,细则见 DEV_GUIDE)
- **复用先行**:页面只组合;重复结构收成**一个**共享组件;颜色/间距/字号/圆角只在 **token** 定义一次。**禁内联 style / raw hex / 复制区块**。
- **浅色 + 红涨绿跌**:涨/正=红 `--bull`,跌/负=绿 `--bear`;走语义 token,禁硬编码方向。
- **数字**:统一 `<Num>`(等宽 `tabular-nums`、不截断、title 全精度、null→破折号)。
- **数据层 DRY**:一个 api client、一端点一 zod、一端点一 hook、一个报价中心(`/quote/realtime` 单轮询扇出);**禁页面内重复 fetch/parse/轮询**;边界过 zod,禁 `as T` 猜 shape。
- **五态**:每块走 `DataBlock`(loading/empty/error/stale/partial),不整页转圈。
- **可信**:每块挂 `SourceBadge`(人话来源,禁渲染端点路径)+ `FreshnessBadge`;AI 结论必挂 `ConfidenceMeter` + `CitationChip`,无引用不渲染断言。
- **不伪造**:数据只来自真端点;缺口走 `../docs/backend/FRONTEND_BACKEND_HANDOFF.md` 写 `FE-HANDOFF-*`,**绝不 mock 当真数据**。
- **图表**:统一 `SuperChart`(lightweight-charts),非时序条形用 visx/d3;**禁 recharts/第二套图库**。
- **文件纪律**:活跃主文件 <300 行;依赖单向 `pages → features → components → lib`;`components/ui` 零业务依赖。

## 质量门 + 分支流(DEV_GUIDE §6/§8)
- 完成定义:`npm run lint && npm run build && npm run test` 全绿(纯函数/model/helper 必 Vitest;关键页 Ladle + Playwright 视觉快照纳入 DoD)。
- 一任务一分支 `claude/<task>`;**code/docs 分开提交**;改前端**别碰 `../src/`(后端)**。
- 实现完**停在分支别自合**,回报证据表 → 架构师 review → ff 合并 `master`。
- 挂载/git 视图可能 desync,以**真实文件 + 测试真跑绿**为准。

## 常用命令
```bash
npm install          # 安装依赖
npm run dev          # 本地开发(:5173,/api 代理到 127.0.0.1:8000)
npm run lint         # tsc --noEmit + eslint
npm run build        # 生产构建
npm run test         # vitest run
npm run ladle        # 组件活目录
```
