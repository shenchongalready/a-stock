import { defineConfig, devices } from "@playwright/test";

/** Ladle 视觉快照(SPECS ⑨:改一处全站可验)。基线:`npm run visual:ladle:update`。 */
export default defineConfig({
  testDir: "./e2e",
  fullyParallel: true,
  retries: 0,
  reporter: "list",
  use: { ...devices["Desktop Chrome"], baseURL: "http://localhost:61000", viewport: { width: 1280, height: 800 } },
  webServer: [
    {
      // 静态 preview(无 HMR websocket,networkidle/截图稳定)。前置 ladle build 见 visual:* 脚本。
      command: "npx ladle preview --port 61000",
      url: "http://localhost:61000",
      reuseExistingServer: true,
      timeout: 120_000,
    },
    {
      // 022B:真实九路由暗态门；只启前端 Vite+MSW，不依赖/写入真后端。
      command: "VITE_MSW=1 npx vite --host 127.0.0.1 --port 61001 --strictPort",
      url: "http://127.0.0.1:61001",
      reuseExistingServer: false,
      timeout: 120_000,
    },
  ],
  // 补审③收紧(治批2坐实的假绿 vector):原 fullPage 2%(1280×800≈2万px)+逐像素 0.2 吞得下
  // 「小卡加两行」与纯色深浅级变化(如 #86868b→#6d6d71,YIQ Δ≈0.099)。收紧为:
  // maxDiffPixels 绝对值(与页面尺寸脱钩,小卡改动同样拦)+ threshold 0.1(恰能抓 AA 加深级色变;
  // pixelmatch 自带抗锯齿忽略,不误伤字体渲染)。基线重置走 `npm run visual:ladle:rebase`(删旧全量重写)。
  expect: { toHaveScreenshot: { maxDiffPixels: 96, threshold: 0.06 } },
});
