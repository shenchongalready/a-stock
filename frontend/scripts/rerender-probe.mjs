/**
 * V-2 报价重渲探针(FE-QA-PERF-QUOTERERENDER 阶段一):
 * 假 React DevTools hook 记每次 commit(时间戳 + 本次真渲染的组件名,fiber flags&PerformedWork),
 * 四组对照分离来源:full(平移盘中+时钟)/ noclock(平移盘中+杀 1Hz 时钟)/
 * weekend(不平移=行情静默+时钟)/ floor(两者皆无=本底)。
 * 行情抖动:init-script 层 patch window.fetch 对 /quote/realtime 返回每拍变价的动态响应
 * (先于 MSW service worker,不改源码不改 fixture);其余端点照走 MSW。
 * 用法:node scripts/rerender-probe.mjs <mode> [seconds] [url]
 */
import { chromium } from "@playwright/test";
import { mkdirSync, writeFileSync } from "node:fs";

const mode = process.argv[2] ?? "full";
const seconds = Number(process.argv[3] ?? 60);
const url = process.argv[4] ?? "http://localhost:5199/";
const shiftToOpen = mode === "full" || mode === "noclock" || mode === "indexonly";
const killClock = mode === "noclock" || mode === "floor";
// indexonly:只抖指数码(000001.SH/399…),自选个股恒值——验证 code-slice 细订阅:无关 tick 不得拉 WatchTable 重渲。
const indexOnly = mode === "indexonly";

const browser = await chromium.launch();
const page = await browser.newPage({ viewport: { width: 1440, height: 900 } });

await page.addInitScript(
  ({ shiftToOpen, killClock, indexOnly }) => {
    // ① 假 DevTools hook:react-dom(dev)加载时若已存在则回调 onCommitFiberRoot。
    const PerformedWork = 1;
    const rrp = { commits: [], premarketRenders: 0 };
    window.__RRP = rrp;
    const nameOf = (f) => {
      const t = f.type;
      if (typeof t === "function") return t.name || "anon";
      if (t && typeof t === "object") {
        if (t.render) return t.render.name || "forwardRef";
        if (t.type) return (t.type.name || "memo") + "(memo)";
      }
      return null;
    };
    // walk(DevTools updateTree 同款剪枝,防历史残留假阳):bail-out 复用的子树 `f.child === f.alternate.child`
    // ——不深入;只有克隆过的分支才看 PerformedWork。此前无剪枝版把初渲残留 flags 当「每拍全页渲」,系统偏差已修。
    const walk = (f, acc, roots, parentRendered) => {
      while (f) {
        const prev = f.alternate;
        const rendered = (f.flags & PerformedWork) !== 0;
        if (rendered) {
          const n = nameOf(f);
          if (n) {
            acc.push(n);
            if (!parentRendered) roots.push(n);
          }
        }
        if (f.child && (!prev || f.child !== prev.child)) walk(f.child, acc, roots, rendered || parentRendered);
        f = f.sibling;
      }
    };
    window.__REACT_DEVTOOLS_GLOBAL_HOOK__ = {
      isDisabled: false,
      supportsFiber: true,
      supportsFlight: false,
      renderers: new Map(),
      inject: () => 1,
      checkDCE: () => {},
      on: () => {},
      off: () => {},
      sub: () => {},
      emit: () => {},
      onScheduleFiberRoot: () => {},
      onCommitFiberUnmount: () => {},
      onPostCommitFiberRoot: () => {},
      onCommitFiberRoot: (_id, root) => {
        const names = [];
        const roots = [];
        try {
          walk(root.current, names, roots, false);
        } catch {
          /* fiber 形变兜底:该 commit 只计数不归因 */
        }
        rrp.commits.push({ t: Math.round(performance.now()), names, roots });
        // DoD① 口径:盘前简报**内容层**(BriefBody/Markdown)——外壳 PremarketBrief 不渲时内容仍可能被传染。
        if (names.includes("BriefBody") || names.includes("PremarketBrief")) rrp.premarketRenders += 1;
      },
    };

    // ② 平移系统时间到 2026-07-10(周五)10:30 上海盘中:session gate 判 open → 轮询开;真时钟照走(1Hz 时钟仍每秒变)。
    if (shiftToOpen) {
      const RealDate = Date;
      const delta = new RealDate("2026-07-10T10:30:00+08:00").getTime() - RealDate.now();
      class ShiftedDate extends RealDate {
        constructor(...args) {
          if (args.length === 0) super(RealDate.now() + delta);
          else super(...args);
        }
        static now() {
          return RealDate.now() + delta;
        }
      }
      window.Date = ShiftedDate;
    }

    // ③ 杀 1Hz 时钟(实验组):拦 setInterval(fn, 1000)。StatusClock 唯一 1000ms interval;30s session tick 不受影响。
    if (killClock) {
      const _si = window.setInterval.bind(window);
      window.setInterval = (fn, ms, ...rest) => (ms === 1000 ? 0 : _si(fn, ms, ...rest));
    }

    // ④ 行情抖动:fetch 层拦 /quote/realtime(先于 MSW SW),每拍变价 → store 必 change 必广播。
    const _fetch = window.fetch.bind(window);
    window.fetch = async (input, init) => {
      const u = String(input instanceof Request ? input.url : input);
      if (u.includes("/api/quote/realtime")) {
        const codes = (new URL(u, location.origin).searchParams.get("ts_codes") ?? "").split(",").filter(Boolean);
        const isIndex = (c) => c.startsWith("000001.SH") || c.startsWith("399");
        const body = codes.map((c) => ({
          ts_code: c,
          name: "探针",
          price: indexOnly && !isIndex(c) ? 100 : 100 + Math.random(),
          pre_close: 100,
          open: 100,
          high: 101,
          low: 99,
          chg: indexOnly && !isIndex(c) ? 0 : Math.random() - 0.5,
          pct_chg: indexOnly && !isIndex(c) ? 0 : (Math.random() - 0.5) * 2,
          volume: 1_000_000,
          amount: 100_000_000,
          quote_time: indexOnly && !isIndex(c) ? "2026-07-10T02:00:00Z" : new Date().toISOString(),
        }));
        return new Response(JSON.stringify(body), { status: 200, headers: { "Content-Type": "application/json" } });
      }
      return _fetch(input, init);
    };
  },
  { shiftToOpen, killClock, indexOnly },
);

await page.goto(url, { waitUntil: "networkidle" });
await page.waitForTimeout(3000); // 首屏渲染/数据落地不计入采样窗
await page.evaluate(() => {
  window.__RRP.commits.length = 0;
  window.__RRP.premarketRenders = 0;
});
await page.waitForTimeout(seconds * 1000);

const rrp = await page.evaluate(() => window.__RRP);
await browser.close();

// 归纳:commits/min、间隔节律分桶(~1s=800-1200ms / ~5s=4000-6000ms / 其它)、组件 histogram。
const ts = rrp.commits.map((c) => c.t);
const gaps = ts.slice(1).map((t, i) => t - ts[i]);
const bucket = { "~1s": 0, "~5s": 0, other: 0 };
for (const g of gaps) {
  if (g >= 800 && g <= 1200) bucket["~1s"] += 1;
  else if (g >= 4000 && g <= 6000) bucket["~5s"] += 1;
  else bucket.other += 1;
}
const hist = {};
for (const c of rrp.commits) for (const n of c.names) hist[n] = (hist[n] ?? 0) + 1;
const top = Object.entries(hist).sort((a, b) => b[1] - a[1]).slice(0, 12);
const rootHist = {};
for (const c of rrp.commits) for (const n of c.roots ?? []) rootHist[n] = (rootHist[n] ?? 0) + 1;
const topRoots = Object.entries(rootHist).sort((a, b) => b[1] - a[1]).slice(0, 15);

const summary = {
  mode,
  seconds,
  commits: rrp.commits.length,
  commitsPerMin: Math.round((rrp.commits.length / seconds) * 60 * 10) / 10,
  gapBuckets: bucket,
  premarketRenders: rrp.premarketRenders,
  topComponents: Object.fromEntries(top),
  renderIslandRoots: Object.fromEntries(topRoots),
};
mkdirSync("screenshots/fe-qa-perf-quotererender", { recursive: true });
writeFileSync(`screenshots/fe-qa-perf-quotererender/probe-${mode}.json`, JSON.stringify({ summary, commits: rrp.commits.slice(0, 400) }, null, 1));
console.log(JSON.stringify(summary, null, 2));
