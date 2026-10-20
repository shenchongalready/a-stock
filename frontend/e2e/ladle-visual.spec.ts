import { test, expect, type Page } from "@playwright/test";
import { THEME_STORAGE_KEY } from "../src/app/themeModel";

async function normalizeLadleCanvas(page: Page) {
  const provider = page.locator(".min-h-screen.bg-page.p-sp-6.text-primary").first();
  await provider.evaluate((node) => node.classList.remove("p-sp-6"));
}

/**
 * 共享组件视觉快照(含五态 variant)。Ladle story id = 文件路径 + 导出名(kebab)。
 * 首次/更新基线:`npm run visual:ladle:update`。
 */
const STORIES = [
  "num--tones",
  "num--edge-cases",
  // DataBlock 五态 variant
  "data-block--loading",
  "data-block--errored",
  "data-block--timed-out",
  "data-block--empty",
  "data-block--ok",
  "data-block--partial",
  "data-block--stale",
  "data-block--empty-kinds", // Ladle 铺底:EmptyState 三 kind
  // 可信层
  "trust--provenance",
  "trust--confidence",
  "trust--citations",
  "trust--badges",
  // Ladle 铺底:主题敏感件深色卡(on-dark)基线
  "trust--badges-on-dark",
  "trust--confidence-on-dark",
  // KPI 读数(亮/暗)
  "stat-cell--light",
  "stat-cell--on-dark",
  // 卡片 / KPI
  "card--standard-card",
  "card--dark-stat-strip",
  "card--sunken-card",
  // 表格
  "data-table--positions",
  "data-table--empty-table",
  // 图表(FE-PERF-CODESPLIT:lazy 占位态 + 就绪态五张)
  "super-chart-lazy--fallbacks",
  "super-chart--intraday-line",
  "super-chart--daily-candles",
  "super-chart--loading",
  "super-chart--empty",
  "super-chart--errored",
  "super-chart--dark-intraday",
  // AI 报告
  "verdict-report--normal",
  "verdict-report--degraded",
  "verdict-report--retracted",
  "evidence-truth--partial-and-stale",
  // 生命周期徽标(FE-4 D-8,暗亮双主题)
  "lifecycle-badge--light-six-stages",
  "lifecycle-badge--dark-six-stages",
  // 今日工作台骨架(FE-3,四组槽:存量形态 + 全空占位形态)
  "today-todo--groups-with-data",
  "today-todo--empty-groups",
  // ⌘K 命令面板(FE-6 story 已存,此处补基线)
  "command-palette--boundary",
  // 加入候选池动作件(FE-1:标准/批量计数/空选 disabled/compact)
  "add-to-pool-button--variants",
  // 候选池区块(FE-2:三组段密表/来源徽标/空态)
  "candidate-pool--grouped-sections",
  "candidate-pool--empty-pool",
  // 状态徽标三页接入(FE-4:头部行/表行上下文·不在池不渲)
  "stage-wire--in-contexts",
  // 产业链映射子块(FE-5 K-4:全量/无统计诚实降级/空态)
  "chain-mapping-block--full-row",
  "chain-mapping-block--no-stats-row",
  "chain-mapping-block--empty-mappings",
  // 定向新闻小节(FE-7 P1 K-5:定向流/空态诚实降级;037 行级强度档:个股按 code/今日 per-item max+名)
  "targeted-news--targeted-flow",
  "targeted-news--targeted-flow-today",
  "targeted-news--targeted-empty",
  // 赛道要点小节(FE-7 P2 K-5 → FE-047 覆盖重构:五态全景 12/12 / 空存量 / degraded 总失败)
  "sector-digest--with-digests",
  "sector-digest--empty-digests",
  "sector-digest--degraded-digests",
  // FE-049 双徽标(时间口径「行情=昨收」红线 + scope 系统公共/个人;null 不渲)
  "sector-digest--provenance-badges",
  // 参数化阶段导航(T1 收编:Decision/Lab/Ops 三份同构归一)
  "stage-nav--stage-nav-row",
  // P0 原语收割(FE-QA-PRIMITIVES:Meter 三形态全态 / Input 家族全态)
  "meter--meter-states",
  "input--input-states",
  // 美学修车(FE-QA-AESTHETIC:A2 灰码词表 / A3 空态三连 / A4 hero 源说明)
  "aesthetic-empties--aesthetic-empties",
  // K-6 模拟校验面(FE-QA-CONFIRM-SIMULATE:verdict 三态 + checks 三态 + preview 弱约束「—」)
  "confirm-simulate-result--simulate-verdicts",
  // K-6 第二步写入接线(FE-QA-CONFIRM-SIMULATE-WIRE:journalWriteGate 两态,与 Dialog 共享逻辑)
  "confirm-simulate-result--write-gate-states",
  // FE-CONSUME-048:行业资金流来源四态 + 备胎百分比 null 诚实占位
  "industry-fund-flow-trust--source-quality-states",
  // FE-CONSUME-050:Ops 首屏占位/滚动挂载 + strategy audit snapshot/null/刷新中
  "ops-consume050--lazy-mount-states",
  "ops-consume050--audit-states",
  // FE-CONSUME-051:single-flight 409 接续提示(亮/暗两态)
  "async-task-conflict-notice--states",
  // FE-P1-2-FIX2:决策两卡定高空态(min-height 三态同高·空态居中·收缩位移归零)
  "decision-empty-states--empty-states",
  // FE-HANDOFF-055:交易日志上传的可保存/无账户禁用两态
  "decision-bias-upload--states",
  // FE-AUDIT-008A:决策卡第二页范围/总量 + URL 状态筛选(390/1280 响应式共用)
  "decision-cards--pagination-and-filter",
  // FE-SHADOW-ANALYSIS-ENTRY-V2:流水入口初始/读取/上传/运行/失败/超时全态
  "shadow-upload-entry--entry-states",
  // FE-AUDIT-006B:后端报价五态 + 关注/已关注/加载/写入中
  "quote-follow-truth--quote-states",
  "quote-follow-truth--follow-states",
  // FE-AUDIT-007A:市场覆盖态/envelope 分页新鲜度/资金净额 null 与真零
  "market-truth--breadth-coverage-states",
  "market-truth--market-envelope-states",
  "market-truth--fund-flow-amount-states",
  // FE-AUDIT-007B:真实零账户页头 + 建户行动空态(无分析 tabs/成交弹窗)
  "portfolio-page--zero-accounts",
  // FE-AUDIT-009B:个人设置 390/1280 双宽 loading/empty/error/configured。
  "settings-page--loading",
  "settings-page--empty",
  "settings-page--error",
  "settings-page--configured",
];

for (const story of STORIES) {
  test(story, async ({ page }) => {
    // 补审③:固定时钟——FreshnessBadge 等相对时间文案(「N 小时前」)随真实时钟漂移,
    // 是快照非确定源(旧 2% 容差一直吞着它);固定后基线确定、容差才能收紧。
    await page.clock.setFixedTime(new Date("2026-07-10T12:00:00+08:00"));
    await page.goto(`/?story=${story}&mode=preview`, { waitUntil: "load" });
    await normalizeLadleCanvas(page);
    await page.evaluate(() => document.fonts.ready);
    await page.waitForTimeout(300);
    await expect(page).toHaveScreenshot(`${story}.png`, { fullPage: true });
  });
}

const RESPONSIVE_STORIES = [
  // FE-K31-CONSUME-024A:ADMIN 独立 AUTO 候选与 USER 零候选分组。
  "auto-theme-candidates--admin-candidates",
  "auto-theme-candidates--user-hidden",
  "data-block--parse-diagnostics",
  "safe-evidence-links--states",
  "market-clock-truth--session-and-quote",
  "decision-cards--state-capabilities",
  "decision-alerts--pagination-and-summary",
  "verdict-report--report-level-citations",
  "market-news-freshness--mixed-freshness",
  "symbol-analysis-failure-notice--failure",
  // FE-BACKLOG-020A:归因可用/不可用/坏响应回退/缺期间 note 真值。
  "portfolio-attribution--states",
  // FE-BACKLOG-021B:目标模式零实盘持仓/统计，诚实说明独立目标数据源尚未落地。
  "portfolio-page--target-mode-truth",
  // FE-K30-CONSUME-023B:快照分页首屏 50 张/末页 1 张与控制状态。
  "portfolio-review--snapshot-pagination",
  // FE-AUDIT-017B:公告业务指标 + Fund/Premarket 固定公开降级摘要(390/1280)。
  "safe-public-projection--states",
  // FE-DARK-THEME-022B:登录页 390/1280 暗态。
  "login-page--light",
  "login-page--dark",
];

for (const story of RESPONSIVE_STORIES) {
  for (const viewport of [{ width: 390, height: 844 }, { width: 1280, height: 800 }]) {
    test(`${story}-${viewport.width}`, async ({ page }) => {
      const diagnostics: string[] = [];
      page.on("console", (message) => {
        if (message.type() === "error" || message.type() === "warning") diagnostics.push(message.text());
      });
      page.on("pageerror", (error) => diagnostics.push(error.message));
      await page.setViewportSize(viewport);
      await page.clock.setFixedTime(new Date("2026-07-10T12:00:00+08:00"));
      await page.goto(`/?story=${story}&mode=preview`, { waitUntil: "load" });
      if (!story.startsWith("login-page--")) await normalizeLadleCanvas(page);
      await page.evaluate(() => document.fonts.ready);
      await page.waitForTimeout(300);
      if (story.startsWith("login-page--")) {
        await expect(page.getByRole("heading", { name: "欢迎回来" })).toBeVisible();
        await expect(page.locator(".shadow-elev-focus")).toHaveCount(1);
        expect(await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth)).toBeLessThanOrEqual(1);
        expect(diagnostics).toEqual([]);
      }
      await expect(page).toHaveScreenshot(`${story}-${viewport.width}.png`, { fullPage: true });
    });
  }
}

const ELEVATION_STORIES = [
  "card--elevation-scale",
  "card--dialog-elevation",
  "command-palette--boundary",
] as const;

for (const story of ELEVATION_STORIES) {
  for (const theme of ["light", "dark"] as const) {
    test(`${story}-${theme}`, async ({ page }) => {
      await page.addInitScript(({ key, value }) => localStorage.setItem(key, value), {
        key: THEME_STORAGE_KEY,
        value: theme,
      });
      await page.goto(`/?story=${story}&mode=preview`, { waitUntil: "load" });
      await normalizeLadleCanvas(page);
      await page.evaluate((value) => {
        document.documentElement.dataset.theme = value;
        document.documentElement.style.colorScheme = value;
      }, theme);
      await page.evaluate(() => document.fonts.ready);
      await expect(page.locator("html")).toHaveAttribute("data-theme", theme);
      await expect(page).toHaveScreenshot(`${story}-${theme}.png`, { fullPage: true });
    });
  }
}

const TRADE_PLAN_ERROR_STORIES = [
  { id: "trade-plan-forms--adopt-error", button: "建卡(仅模拟)", fill: true },
  { id: "trade-plan-forms--adjust-error", button: "保存调整", fill: false },
  { id: "trade-plan-forms--confirm-error", button: "模拟校验", fill: false },
] as const;

for (const story of TRADE_PLAN_ERROR_STORIES) {
  for (const theme of ["light", "dark"] as const) {
    for (const viewport of [{ width: 390, height: 844 }, { width: 1280, height: 800 }]) {
      test(`${story.id}-${theme}-${viewport.width}`, async ({ page }) => {
        const writes: string[] = [];
        page.on("request", (request) => {
          if (["POST", "PATCH"].includes(request.method())) writes.push(request.url());
        });
        await page.setViewportSize(viewport);
        await page.addInitScript(({ key, value }) => localStorage.setItem(key, value), {
          key: THEME_STORAGE_KEY,
          value: theme,
        });
        await page.goto(`/?story=${story.id}&mode=preview`, { waitUntil: "load" });
        await normalizeLadleCanvas(page);
        await page.evaluate((value) => {
          document.documentElement.dataset.theme = value;
          document.documentElement.style.colorScheme = value;
        }, theme);
        await expect(page.locator("html")).toHaveAttribute("data-theme", theme);
        const dialog = page.getByRole("dialog");
        await expect(dialog).toBeVisible();
        if (story.fill) await dialog.getByLabel(/计划价/).fill("-1");
        await dialog.getByRole("button", { name: story.button }).click();
        await expect(dialog.getByRole("alert", { name: "价格字段校验错误" })).toBeVisible();
        expect(await dialog.evaluate((node) => node.contains(document.activeElement))).toBe(true);
        expect(writes).toEqual([]);
        expect(await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth)).toBeLessThanOrEqual(1);
        await expect(page).toHaveScreenshot(`${story.id}-${theme}-${viewport.width}.png`, { fullPage: true });
      });
    }
  }
}

const APP_BASE = "http://127.0.0.1:61001";
type AppRoute = {
  id: string;
  path: string;
  readyText: string;
  readySelector?: string;
  readyButton?: string;
  lazy?: { label: string; readyText: string };
  focus?: boolean;
  focusFact?: string;
};

const APP_ROUTES: readonly AppRoute[] = [
  { id: "today", path: "/", readyText: "待验证", lazy: { label: "市场快讯", readyText: "快报" }, focus: true },
  { id: "symbol", path: "/s/600519.SH", readyText: "贵州茅台", readySelector: "canvas", focus: true },
  { id: "decision", path: "/decision", readyText: "贵州茅台", lazy: { label: "行为偏差", readyText: "行为偏差分析" }, focus: true },
  { id: "portfolio", path: "/portfolio", readyText: "未接券商 API · 持仓由成交流水汇总。", readyButton: "贵州茅台", focus: true },
  { id: "discover", path: "/discover", readyText: "贵州茅台", focus: true },
  { id: "market", path: "/market", readyText: "宁德时代", focus: true, focusFact: "市场状态 · 交易中" },
  { id: "lab", path: "/lab", readyText: "贵州茅台 · 九段研判", lazy: { label: "报告就绪", readyText: "报告就绪度" }, focus: true },
  { id: "settings", path: "/settings", readyText: "尚无 LLM Profile" },
  { id: "ops", path: "/ops", readyText: "Tushare 行情", lazy: { label: "数据同步", readyText: "同步策略" }, focus: true },
];

async function switchTheme(page: Page, value: "light" | "dark") {
  await page.evaluate(({ key, next }) => {
    localStorage.setItem(key, next);
    window.dispatchEvent(new StorageEvent("storage", { key, newValue: next }));
  }, { key: THEME_STORAGE_KEY, next: value });
  await expect(page.locator("html")).toHaveAttribute("data-theme", value);
}

async function waitForRouteReady(page: Page, route: AppRoute) {
  await expect(page.getByText(route.readyText, { exact: true }).first()).toBeVisible();
  if (route.readySelector) await expect(page.locator(route.readySelector).first()).toBeVisible();
  if (route.readyButton) await expect(page.getByRole("button", { name: new RegExp(route.readyButton) })).toBeVisible();
  expect(new URL(page.url()).pathname).toBe(route.path);
}

async function mountRepresentativeLazySection(page: Page, route: AppRoute) {
  if (!route.lazy) return;
  const mount = page.locator(`[data-lazy-mount="${route.lazy.label}"]`);
  await mount.scrollIntoViewIfNeeded();
  await expect(mount).toHaveAttribute("data-lazy-state", "mounted");
  await expect(page.getByText(route.lazy.readyText, { exact: true }).first()).toBeVisible();
  await page.evaluate(() => window.scrollTo(0, 0));
  await expect.poll(() => page.evaluate(() => window.scrollY)).toBe(0);
}

async function revealRouteFocus(page: Page, route: AppRoute) {
  if (route.id !== "discover") return;
  await page.getByPlaceholder("如:PE<30 且 ROE>15% 的白酒龙头").fill("PE<30 且 ROE>15%");
  await page.getByRole("button", { name: "解析选股" }).click();
  await expect(page.getByText(/^已选 /)).toBeVisible();
}

async function readSurfaceCounts(page: Page) {
  return page.evaluate(() => ({
    cards: document.querySelectorAll("main section").length,
    rows: document.querySelectorAll("main [role=row], main tbody tr, main [data-review-card]").length,
    canvas: document.querySelectorAll("main canvas").length,
  }));
}

for (const route of APP_ROUTES) {
  for (const theme of ["light", "dark"] as const) {
    for (const viewport of [{ width: 390, height: 844 }, { width: 1280, height: 800 }]) {
      test(`${theme}-route--${route.id}-${viewport.width}`, async ({ page }) => {
      const diagnostics: string[] = [];
      const businessRequests: string[] = [];
      page.on("console", (message) => {
        if (message.type() === "error" || message.type() === "warning") diagnostics.push(message.text());
      });
      page.on("pageerror", (error) => diagnostics.push(error.message));
      page.on("request", (request) => {
        if (request.url().includes("/api/") && ["GET", "POST", "PATCH", "PUT", "DELETE"].includes(request.method())) {
          businessRequests.push(`${request.method()} ${new URL(request.url()).pathname}`);
        }
      });
      await page.setViewportSize(viewport);
      await page.addInitScript(({ key, value }) => localStorage.setItem(key, value), { key: THEME_STORAGE_KEY, value: theme });
      await page.clock.setFixedTime(new Date("2026-07-21T10:30:00+08:00"));
      await page.goto(`${APP_BASE}${route.path}`, { waitUntil: "load" });
      await expect(page.locator("html")).toHaveAttribute("data-theme", theme);
      await expect(page.locator("main")).toBeVisible();
      await waitForRouteReady(page, route);
      await revealRouteFocus(page, route);
      await mountRepresentativeLazySection(page, route);
      await page.evaluate(() => document.fonts.ready);

      expect(await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth)).toBeLessThanOrEqual(1);
      await expect(page.locator("main .shadow-elev-focus")).toHaveCount(route.focus ? 1 : 0);
      if (route.focusFact) await expect(page.locator("main .shadow-elev-focus")).toContainText(route.focusFact);
      await expect(page).toHaveScreenshot(`${theme}-route--${route.id}-${viewport.width}.png`);

      const surfaceCounts = await readSurfaceCounts(page);
      await page.locator("main").evaluate((node) => { node.dataset.themeProbe = "stable"; });
      await page.getByRole("banner").evaluate((node) => { node.dataset.themeProbe = "stable"; });
      const requestCount = businessRequests.length;
      await switchTheme(page, theme === "dark" ? "light" : "dark");
      await switchTheme(page, theme);
      await page.waitForTimeout(100);
      expect(businessRequests).toHaveLength(requestCount);
      await expect(page.locator("main")).toHaveAttribute("data-theme-probe", "stable");
      await expect(page.getByRole("banner")).toHaveAttribute("data-theme-probe", "stable");
      await waitForRouteReady(page, route);
      expect(await readSurfaceCounts(page)).toEqual(surfaceCounts);

      if (route.id === "today") {
        await page.keyboard.press("Control+k");
        const dialog = page.getByRole("dialog", { name: "命令面板" });
        await expect(dialog).toBeVisible();
        await expect(dialog).toHaveAccessibleName("命令面板");
        const commandInput = dialog.locator("input");
        await expect(commandInput).toBeFocused();
        await commandInput.press("Escape");
        await expect(dialog).toBeHidden();
        expect(businessRequests).toHaveLength(requestCount);
      }
      if (viewport.width === 390) {
        await page.getByRole("button", { name: "打开导航菜单" }).click();
        const navDialog = page.getByRole("dialog", { name: "导航" });
        await expect(navDialog).toBeVisible();
        await expect(navDialog).toHaveAccessibleDescription("选择页面并关闭移动导航");
        await page.keyboard.press("Escape");
        await expect(navDialog).toBeHidden();
        expect(businessRequests).toHaveLength(requestCount);
      }
      expect(diagnostics).toEqual([]);
      });
    }
  }
}
