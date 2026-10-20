import { describe, expect, it } from "vitest";
import { navigationForRole } from "./nav";

describe("个人设置 / Ops 权限导航矩阵", () => {
  it.each(["USER", "user"])("%s 可达 settings 但不可发现 ops", (role) => {
    const paths = navigationForRole(role).map((item) => item.path);
    expect(paths).toContain("/settings");
    expect(paths).not.toContain("/ops");
  });

  it.each(["ADMIN", "admin"])("%s 同时可发现 settings 与 ops", (role) => {
    const paths = navigationForRole(role).map((item) => item.path);
    expect(paths).toContain("/settings");
    expect(paths).toContain("/ops");
  });
});
