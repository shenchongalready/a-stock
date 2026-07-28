/**
 * FE-PERF-CLS-MULTIPAGE:量三页(Decision/个股/首页)各卡稳定态高度,作 skeletonHeight 佐证。
 * 跑法:VITE_MSW=1 dev server 起后 `node scripts/cls-heights-probe.mjs`(PROBE_BASE 可覆盖,默认 5174)。
 * 视口 1280×800 对齐 web-vitals-runner;输出 JSON(stdout + web/screenshots/fe-perf-cls-multipage/heights.json)。
 */
import { chromium } from "@playwright/test";
import { probeLogin, probeLogout } from "./probe-login.mjs";
import { mkdirSync, writeFileSync } from "node:fs";
import { join, dirname } from "node:path";
import { fileURLToPath } from "node:url";

const BASE = process.env.PROBE_BASE ?? "http://localhost:5174";
const WEB = join(dirname(fileURLToPath(import.meta.url)), "..");
const OUT_DIR = join(WEB, "screenshots", "fe-perf-cls-multipage");

const browser = await chromium.launch();
const page = await browser.newPage({ viewport: { width: 1280, height: 800 } });
// FE-P1-2-FIX2 ②:登录后量(未登录=鉴权门前基准可能偏);无凭据如实标注。
const authed = await probeLogin(page, BASE);
const out = { base: BASE, viewport: "1280x800", authed, pages: {} };

/** 量 main 下每个 Card(section)高 + 标题头 + 内容体(体高≈DataBlock 稳定态可参考值)。 */
async function measureCards() {
  return page.evaluate(() => {
    const cards = [];
    document.querySelectorAll("main section").forEach((card) => {
      const header = card.querySelector(":scope > div:first-child");
      const title = (header?.textContent ?? "").trim().slice(0, 20);
      cards.push({
        title,
        card: Math.round(card.getBoundingClientRect().height),
        header: header ? Math.round(header.getBoundingClientRect().height) : 0,
      });
    });
    const secs = {};
    document.querySelectorAll("[id^='sec-']").forEach((el) => {
      secs[el.id] = Math.round(el.getBoundingClientRect().height);
    });
    return { cards, secs };
  });
}

async function goto(route) {
  await page.goto(BASE + route, { waitUntil: "networkidle" });
  await page.waitForTimeout(1500); // 数据落地稳定窗
}

// ① Decision
await goto("/decision");
out.pages["/decision"] = await measureCards();
// 卡网格/表格细粒度
out.pages["/decision"].details = await page.evaluate(() => {
  const g = document.querySelector("#sec-cards .grid");
  const alertsTable = document.querySelector("#sec-alerts .overflow-hidden.rounded-card.border");
  return {
    cardsGrid: g ? Math.round(g.getBoundingClientRect().height) : null,
    alertsTable: alertsTable ? Math.round(alertsTable.getBoundingClientRect().height) : null,
  };
});

// ② 个股(runner 同款标的)
await goto("/s/600519.SH");
out.pages["/s/600519.SH"] = await measureCards();
// evidence 7 tab 逐个激活量 tabpanel 稳定高
const tabHeights = {};
for (const label of ["资金", "估值", "基本面", "因子", "行业对标", "事件公告", "新闻研报"]) {
  await page.getByRole("tab", { name: label }).click();
  await page.waitForTimeout(1200);
  tabHeights[label] = await page.evaluate(() => {
    const p = document.querySelector('[role="tabpanel"][data-state="active"]');
    return p ? Math.round(p.getBoundingClientRect().height) : null;
  });
}
out.pages["/s/600519.SH"].tabs = tabHeights;

// ③ 首页
await goto("/");
out.pages["/"] = await measureCards();

await probeLogout(page, BASE); // session 用后清
await browser.close();
mkdirSync(OUT_DIR, { recursive: true });
writeFileSync(join(OUT_DIR, "heights.json"), JSON.stringify(out, null, 2));
console.log(JSON.stringify(out, null, 2));
