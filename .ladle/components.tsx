import type { GlobalProvider } from "@ladle/react";
import "@fontsource-variable/inter";
import "@fontsource-variable/jetbrains-mono";
import "../src/styles/index.css";

/** 全站 token/字体注入 + 浅色画布,改一处全站可验(SPECS ⑨ Ladle 活目录)。 */
export const Provider: GlobalProvider = ({ children }) => (
  <div className="min-h-screen bg-page p-sp-6 text-primary">{children}</div>
);
