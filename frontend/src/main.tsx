import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import "@fontsource-variable/inter";
import "@fontsource-variable/jetbrains-mono";
import "./styles/index.css";
import { AppProviders } from "./app/providers";
import { AppRouter } from "./app/router";

/** 仅 VITE_MSW=1 时启用契约 mock(动态 import,生产主包不含 msw)。 */
async function enableMocking() {
  if (import.meta.env.VITE_MSW !== "1") return;
  const { worker } = await import("./api/msw/browser");
  await worker.start({ onUnhandledRequest: "bypass" });
}

const rootEl = document.getElementById("root");
if (!rootEl) throw new Error("#root 未找到");

enableMocking().then(() => {
  createRoot(rootEl).render(
    <StrictMode>
      <AppProviders>
        <AppRouter />
      </AppProviders>
    </StrictMode>,
  );
});
