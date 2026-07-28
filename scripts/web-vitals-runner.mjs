#!/usr/bin/env node
/**
 * Web Vitals 仓内专用 runner(FE-QA-FIX-BATCH3 补证)。
 * 背景:受控浏览器(Chrome MCP)不暴露 PerformanceObserver → 本 runner 用 Playwright standalone Chromium 采真值。
 * 用法:先 `VITE_MSW=1 npx vite build && npx vite preview --port 4173`,再 `node scripts/web-vitals-runner.mjs [输出.json]`。
 * 采集:LCP(largest-contentful-paint)/ CLS(layout-shift 累计·排除输入后位移)/ TBT(longtask Σ(dur-50))/
 *      TTI 近似(最后一个 long task 结束点,6s 静默窗;非 Lighthouse 精确 TTI,诚实标 approx)。
 * 阈值(S2):CLS>0.1 / 首包 gzip>250KB / 单路由块 gzip>200KB → 超标写入 findings。
 */
import { chromium } from "@playwright/test";
import { writeFileSync, readFileSync, readdirSync } from "node:fs";
import { gzipSync } from "node:zlib";
import { join, dirname } from "node:path";
import { fileURLToPath } from "node:url";

const WEB = join(dirname(fileURLToPath(import.meta.url)), "..");
const BASE = process.env.VITALS_BASE ?? "http://localhost:4173";
const ROUTES = ["/", "/market", "/ops", "/s/600519.SH", "/portfolio", "/decision"];
const THRESHOLDS = { cls: 0.1, entryGzipKB: 250, chunkGzipKB: 200 };

const initScript = () => {
  const w = window;
  w.__vitals = { lcp: null, cls: 0, clsEntries: 0, longTasks: [], fcp: null };
  new PerformanceObserver((l) => {
    for (const e of l.getEntries()) w.__vitals.lcp = { time: e.startTime, size: e.size, tag: e.element?.tagName ?? null };
  }).observe({ type: "largest-contentful-paint", buffered: true });
  new PerformanceObserver((l) => {
    for (const e of l.getEntries()) {
      if (!e.hadRecentInput) {
        w.__vitals.cls += e.value;
        w.__vitals.clsEntries += 1;
      }
    }
  }).observe({ type: "layout-shift", buffered: true });
  new PerformanceObserver((l) => {
    for (const e of l.getEntries()) w.__vitals.longTasks.push({ start: e.startTime, dur: e.duration });
  }).observe({ type: "longtask", buffered: true });
  new PerformanceObserver((l) => {
    for (const e of l.getEntries()) if (e.name === "first-contentful-paint") w.__vitals.fcp = e.startTime;
  }).observe({ type: "paint", buffered: true });
};

// bundle 阈值:入口 HTML 引用的 JS gzip 合计=首包;其余 chunk 逐个对 200KB 线
function bundleReport() {
  const dist = join(WEB, "dist");
  const html = readFileSync(join(dist, "index.html"), "utf-8");
  const entryFiles = [...html.matchAll(/(?:src|href)="\/(assets\/[^"]+\.js)"/g)].map((m) => m[1]);
  const chunks = readdirSync(join(dist, "assets")).filter((f) => f.endsWith(".js"));
  const gz = (f) => Math.round(gzipSync(readFileSync(join(dist, "assets", f.replace(/^assets\//, "")))).length / 1024);
  const entryGzipKB = entryFiles.reduce((s, f) => s + gz(f), 0);
  const perChunk = chunks.map((f) => ({ file: f, gzipKB: gz(f), entry: entryFiles.includes(`assets/${f}`) }));
  return { entryFiles, entryGzipKB, chunks: perChunk.sort((a, b) => b.gzipKB - a.gzipKB) };
}

const browser = await chromium.launch();
const out = { base: BASE, method: "Playwright standalone Chromium;LCP/CLS/TBT 真观测;TTI=最后 longtask 结束点(approx)", pages: [], bundle: bundleReport(), findings: [] };

for (const route of ROUTES) {
  const page = await browser.newPage({ viewport: { width: 1280, height: 800 } });
  await page.addInitScript(initScript);
  const t0 = Date.now();
  await page.goto(BASE + route, { waitUntil: "networkidle" });
  await page.waitForTimeout(6000); // 静默窗:等 LCP 终值/CLS 尾部/最后 longtask
  const v = await page.evaluate(() => {
    const w = window;
    const tbt = w.__vitals.longTasks.filter((t) => w.__vitals.fcp == null || t.start >= w.__vitals.fcp).reduce((s, t) => s + Math.max(0, t.dur - 50), 0);
    const lastLong = w.__vitals.longTasks.at(-1);
    return {
      fcp: w.__vitals.fcp == null ? null : Math.round(w.__vitals.fcp),
      lcp: w.__vitals.lcp ? { ms: Math.round(w.__vitals.lcp.time), tag: w.__vitals.lcp.tag } : null,
      cls: Math.round(w.__vitals.cls * 1000) / 1000,
      clsEntries: w.__vitals.clsEntries,
      tbtMs: Math.round(tbt),
      ttiApproxMs: lastLong ? Math.round(lastLong.start + lastLong.dur) : (w.__vitals.fcp == null ? null : Math.round(w.__vitals.fcp)),
      longTasks: w.__vitals.longTasks.length,
    };
  });
  out.pages.push({ route, wallMs: Date.now() - t0, ...v });
  if (v.cls > THRESHOLDS.cls) out.findings.push({ kind: "CLS", route, value: v.cls, threshold: THRESHOLDS.cls });
  console.log(`${route}: FCP=${v.fcp}ms LCP=${v.lcp?.ms}ms CLS=${v.cls}(${v.clsEntries}段) TBT=${v.tbtMs}ms TTI≈${v.ttiApproxMs}ms longtask=${v.longTasks}`);
  await page.close();
}
await browser.close();

if (out.bundle.entryGzipKB > THRESHOLDS.entryGzipKB) out.findings.push({ kind: "首包", value: `${out.bundle.entryGzipKB}KB gz`, threshold: `${THRESHOLDS.entryGzipKB}KB` });
for (const c of out.bundle.chunks) {
  if (!c.entry && c.gzipKB > THRESHOLDS.chunkGzipKB) out.findings.push({ kind: "路由块", file: c.file, value: `${c.gzipKB}KB gz`, threshold: `${THRESHOLDS.chunkGzipKB}KB` });
}
console.log(`bundle: 首包 gzip=${out.bundle.entryGzipKB}KB;最大 chunk=${out.bundle.chunks[0]?.file} ${out.bundle.chunks[0]?.gzipKB}KB`);
console.log(`findings: ${out.findings.length} 条`, JSON.stringify(out.findings));
writeFileSync(process.argv[2] ?? "/tmp/web-vitals.json", JSON.stringify(out, null, 2));
console.log("written:", process.argv[2] ?? "/tmp/web-vitals.json");
