import { afterAll, beforeAll, describe, expect, it } from "vitest";
import { setupServer } from "msw/node";
import { linkTradePlanSchema } from "@/api/schemas/decision";
import { handlers } from "./handlers";

const server = setupServer(...handlers);

beforeAll(() => server.listen({ onUnhandledRequest: "error" }));
afterAll(() => server.close());

async function linkTrade(tradeId: number) {
  const response = await fetch(`${window.location.origin}/api/trade-plans/11/link-trade`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ trade_id: tradeId }),
  });
  expect(response.status).toBe(200);
  return linkTradePlanSchema.parse(await response.json());
}

describe("MSW K-23 成交累计镜像", () => {
  it("40/100 与同 fill 重试保持 QUEUED，补 60 后才返回 FILLED 100/2", async () => {
    const partial = await linkTrade(340);
    const duplicate = await linkTrade(340);
    const complete = await linkTrade(360);

    expect(partial).toMatchObject({ status: "QUEUED", filled_shares: 40, fill_count: 1 });
    expect(duplicate).toMatchObject({ status: "QUEUED", filled_shares: 40, fill_count: 1 });
    expect(complete).toMatchObject({ status: "FILLED", filled_shares: 100, fill_count: 2 });
  });
});
