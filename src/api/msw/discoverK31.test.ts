import { afterAll, beforeAll, describe, expect, it } from "vitest";
import { setupServer } from "msw/node";
import { handlers } from "./handlers";

const server = setupServer(...handlers);
const base = `${window.location.origin}/api`;

async function json(path: string, init?: RequestInit) {
  const response = await fetch(`${base}${path}`, init);
  expect(response.ok).toBe(true);
  return response.json() as Promise<unknown>;
}

describe("K-31 MSW 默认真路由", () => {
  beforeAll(() => server.listen({ onUnhandledRequest: "error" }));
  afterAll(() => server.close());

  it("普通 themes 隔离 AUTO，收养/拒绝只改变独立候选真值", async () => {
    const ordinary = await json("/themes") as Array<{ id: number; kind: string }>;
    expect(ordinary.every((theme) => theme.kind !== "AUTO")).toBe(true);

    const first = await json("/admin/themes/auto-candidates?status=ACTIVE&limit=50&offset=0") as {
      rows: Array<{ id: number; kind: string }>;
      total: number;
    };
    expect(first.rows.map((theme) => theme.id)).toEqual([202, 201, 200]);
    expect(first.total).toBe(3);

    const adopted = await json("/admin/themes/202/adopt", { method: "POST" }) as { kind: string };
    expect(adopted.kind).toBe("SYSTEM");
    const afterAdopt = await json("/admin/themes/auto-candidates?status=ACTIVE&limit=50&offset=0") as { total: number };
    expect(afterAdopt.total).toBe(2);
    const ordinaryAfter = await json("/themes") as Array<{ id: number; kind: string }>;
    expect(ordinaryAfter).toContainEqual(expect.objectContaining({ id: 202, kind: "SYSTEM" }));

    const rejected = await json("/admin/themes/201/reject", { method: "POST" }) as { status: string };
    expect(rejected.status).toBe("ARCHIVED");
    const afterReject = await json("/admin/themes/auto-candidates?status=ACTIVE&limit=50&offset=0") as { total: number };
    expect(afterReject.total).toBe(1);
  });
});
