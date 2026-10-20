import { setupWorker } from "msw/browser";
import { handlers } from "./handlers";

/** 浏览器契约 mock worker(后端没起时本地开发用;需 `public/mockServiceWorker.js`,按需启用)。 */
export const worker = setupWorker(...handlers);
