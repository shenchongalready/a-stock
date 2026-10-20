import { useState } from "react";
import { NavLink, useLocation } from "react-router-dom";
import * as RadixDialog from "@radix-ui/react-dialog";
import { Menu, X } from "lucide-react";
import { cn } from "@/lib/cn";
import { APP_NAME } from "@/lib/constants";
import { useAuth } from "./auth";
import { ALL_NAV, navigationForRole, type NavItem } from "./nav";


/** 当前路由 → 导航项 label(最长前缀匹配;"/" 仅精确;/s/600519 → 个股)。 */
export function currentNavLabel(pathname: string): string {
  let hit: NavItem | undefined;
  for (const item of ALL_NAV) {
    const match = item.path === "/" ? pathname === "/" : pathname === item.path || pathname.startsWith(`${item.path}/`);
    if (match && (!hit || item.path.length > hit.path.length)) hit = item;
  }
  return hit?.label ?? APP_NAME;
}

/**
 * 移动端主导航抽屉(FE-QA-FIX-BATCH3 F1:390px 顶栏溢出 → lg 以下主导航收进抽屉)。
 * Radix Dialog 右侧板(自带 scrim/焦点圈/Esc);选中导航即关。桌面(lg+)不渲染。
 */
export function MobileNav() {
  const [open, setOpen] = useState(false);
  const { role } = useAuth();
  return (
    <RadixDialog.Root open={open} onOpenChange={setOpen}>
      <RadixDialog.Trigger
        className="flex h-8 w-8 shrink-0 items-center justify-center rounded-btn text-secondary transition-colors hover:bg-sunken lg:hidden"
        aria-label="打开导航菜单"
      >
        <Menu size={18} aria-hidden />
      </RadixDialog.Trigger>
      <RadixDialog.Portal>
        <RadixDialog.Overlay className="fixed inset-0 z-50 bg-scrim backdrop-blur-sm lg:hidden" />
        <RadixDialog.Content className="fixed inset-y-0 right-0 z-50 flex w-72 max-w-[85vw] flex-col gap-sp-2 overflow-y-auto border-l border-line bg-card p-sp-4 shadow-elev-2 focus:outline-none lg:hidden">
          <div className="flex items-center justify-between">
            <RadixDialog.Title className="text-sm font-semibold text-primary">导航</RadixDialog.Title>
            <RadixDialog.Description className="sr-only">选择页面并关闭移动导航</RadixDialog.Description>
            <RadixDialog.Close className="rounded-btn p-sp-1 text-meta transition-colors hover:bg-sunken hover:text-primary" aria-label="关闭导航菜单">
              <X size={16} aria-hidden />
            </RadixDialog.Close>
          </div>
          <nav className="flex flex-col gap-sp-1" aria-label="主导航">
            {navigationForRole(role).map((item) => (
              <NavLink
                key={item.id}
                to={item.path}
                end={item.path === "/"}
                onClick={() => setOpen(false)}
                className={({ isActive }) =>
                  cn(
                    "flex items-center gap-sp-3 rounded-btn px-sp-3 py-sp-2 text-sm transition-colors",
                    isActive ? "bg-sunken font-medium text-primary" : "text-secondary hover:bg-sunken hover:text-primary",
                  )
                }
              >
                <item.icon size={16} aria-hidden />
                <span className="flex min-w-0 flex-col">
                  <span>{item.label}</span>
                  <span className="truncate text-[11px] text-meta">{item.desc}</span>
                </span>
              </NavLink>
            ))}
          </nav>
        </RadixDialog.Content>
      </RadixDialog.Portal>
    </RadixDialog.Root>
  );
}

/** 移动端顶栏当前页名(lg 以下顶栏不显 tabs,以页名指位)。 */
export function CurrentPageName() {
  const { pathname } = useLocation();
  return <span className="truncate text-sm font-medium text-primary lg:hidden">{currentNavLabel(pathname)}</span>;
}
