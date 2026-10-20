import { describe, it, expect } from "vitest";
import { authUserSchema, loginResultSchema } from "./auth";
import { parseStrict } from "./common";

describe("authUserSchema(/auth/me)", () => {
  it("role 缺省 user;额外键 passthrough", () => {
    const u = authUserSchema.parse({ id: 1, username: "a", extra_flag: true });
    expect(u.role).toBe("user");
    expect((u as { extra_flag?: boolean }).extra_flag).toBe(true);
  });
  it("完整用户解析", () => {
    const u = parseStrict(authUserSchema, { id: 7, username: "research", role: "admin", display_name: "研究员", email: "a@b.cn", status: "active" });
    expect(u.username).toBe("research");
    expect(u.role).toBe("admin");
  });
  it("缺 id/username 抛错(→ guest)", () => {
    expect(() => parseStrict(authUserSchema, { foo: 1 })).toThrow();
  });
});

describe("loginResultSchema(/auth/login)", () => {
  it("取 user,session 多余键被 strip 不报错", () => {
    const r = loginResultSchema.parse({ user: { id: 1, username: "a" }, session: { id: "s1" } });
    expect(r.user.username).toBe("a");
  });
});
