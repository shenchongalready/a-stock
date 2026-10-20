import { fireEvent, render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { describe, it, expect, vi } from "vitest";
import { currentNavLabel } from "./MobileNav";
import { MobileNav } from "./MobileNav";

vi.mock("./auth", () => ({ useAuth: () => ({ role: "USER" }) }));

describe("currentNavLabel · 批3 F1(移动顶栏当前页名)", () => {
  it("根路径精确匹配今日(不被前缀吞)", () => {
    expect(currentNavLabel("/")).toBe("今日");
  });
  it("个股详情走最长前缀(/s/600519.SH → 个股)", () => {
    expect(currentNavLabel("/s")).toBe("个股");
    expect(currentNavLabel("/s/600519.SH")).toBe("个股");
  });
  it("运维/研究等一级页", () => {
    expect(currentNavLabel("/ops")).toBe("运维");
    expect(currentNavLabel("/settings")).toBe("设置");
    expect(currentNavLabel("/lab")).toBe("研究");
    expect(currentNavLabel("/market")).toBe("市场");
  });
  it("未知路径兜底应用名(不伪造页名)", () => {
    expect(currentNavLabel("/nowhere")).toBe("灵机终端");
  });

  it("移动抽屉使用 semantic elev-2 并提供完整 Radix 语义", async () => {
    render(
      <MemoryRouter>
        <MobileNav />
      </MemoryRouter>,
    );
    fireEvent.click(screen.getByRole("button", { name: "打开导航菜单" }));
    const dialog = await screen.findByRole("dialog", { name: "导航" });
    expect(dialog).toHaveClass("shadow-elev-2");
    expect(dialog).toHaveAccessibleDescription("选择页面并关闭移动导航");
  });
});
