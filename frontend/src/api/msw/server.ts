import { setupServer } from "msw/node";
import { handlers } from "./handlers";

/** Vitest/Node 契约 mock server(P2 页面/hook 测试 setupFiles 中 listen)。 */
export const server = setupServer(...handlers);
