/**
 * FE-PERF-CODESPLIT:按路由量首屏 JS(gzip)——Playwright 打开路由记录加载的 .js 文件,
 * 对 dist 产物逐个 gzip 求和。跑法:先 `npm run build && npx vite preview --port 4173`,
 * 再 `node scripts/first-screen-js.mjs`(FSJS_BASE 可覆盖)。
 */
import { chromium } from "@playwright/test";
import { probeLogin, probeLogout } from "./probe-login.mjs";
import { execSync } from "node:child_process";
import { join, dirname, basename } from "node:path";
import { fileURLToPath } from "node:url";

const BASE = process.env.FSJS_BASE ?? "http://localhost:4173";
const ROUTES = ["/", "/s/600519.SH", "/lab", "/decision", "/portfolio"];
const WEB = join(dirname(fileURLToPath(import.meta.url)), "..");

const browser = await chromium.launch();
// FE-P1-2-FIX2 ②:单 context 共享登录 cookie(原每路由独立 context=量的是鉴权门前状态·测错对象)。
const context = await browser.newContext({ viewport: { width: 1280, height: 800 } });
const loginPage = await context.newPage();
const authed = await probeLogin(loginPage, BASE);
await loginPage.close();
for (const route of ROUTES) {
  const page = await context.newPage();
  const files = new Set();
  page.on("response", (r) => {
    const u = new URL(r.url());
    if (u.pathname.endsWith(".js")) files.add(u.pathname);
  });
  await page.goto(BASE + route, { waitUntil: "networkidle" });
  await page.waitForTimeout(2500);
  let total = 0;
  const parts = [];
  for (const p of files) {
    try {
      const gz = Number(execSync(`gzip -c "${join(WEB, "dist", p)}" | wc -c`).toString().trim());
      total += gz;
      parts.push({ file: basename(p), gzKB: Math.round(gz / 102.4) / 10 });
    } catch {
      parts.push({ file: basename(p), gzKB: null }); // 非 dist 文件(如 sw)跳过
    }
  }
  parts.sort((a, b) => (b.gzKB ?? 0) - (a.gzKB ?? 0));
  console.log(`${route}: ${Math.round(total / 1024)}KB gzip(${files.size} files)`);
  for (const x of parts.slice(0, 6)) console.log(`   ${x.gzKB}KB  ${x.file}`);
  await page.close();
}
console.log(authed ? "(登录态量测)" : "(⚠ 鉴权门前量测·数字非受保护页真值)");
const lastPage = await context.newPage();
await probeLogout(lastPage, BASE); // session 用后清
await browser.close();
