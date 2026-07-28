/**
 * FE-P1-2-FIX2 ②:探针共用登录(first-screen-js / cls-heights-probe)。
 * 凭据走 env PROBE_USER / PROBE_PASS(★禁硬编码);无凭据→如实警告并返回 false
 * (调用方照量·输出标注「鉴权门前状态」)。走 UI 登录(前端 client 自带 CSRF 处理)。
 * session 用后清:调用方结束时 await probeLogout(page)。
 */
export async function probeLogin(page, base) {
  const user = process.env.PROBE_USER;
  const pass = process.env.PROBE_PASS;
  if (!user || !pass) {
    console.log("⚠ 未设 PROBE_USER/PROBE_PASS——未登录,以下量的是鉴权门前状态");
    return false;
  }
  await page.goto(base + "/login", { waitUntil: "networkidle" });
  await page.locator("form input").first().fill(user);
  await page.locator('input[type="password"]').fill(pass);
  await page.locator('button[type="submit"]').click();
  try {
    await page.waitForURL((u) => !String(u).includes("/login"), { timeout: 8000 });
    console.log("✓ 已登录(受保护页真值)");
    return true;
  } catch {
    console.log("⚠ 登录未跳转(凭据错/后端未起)——以下量的是鉴权门前状态");
    return false;
  }
}

/** session 用后清(登出失败不挡收尾)。 */
export async function probeLogout(page, base) {
  await page.request.post(base + "/api/auth/logout").catch(() => {});
}
