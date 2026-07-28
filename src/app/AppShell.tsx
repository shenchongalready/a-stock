import { Suspense, useEffect, useState } from "react";
import { NavLink, Outlet } from "react-router-dom";
import { Search } from "lucide-react";
import { cn } from "@/lib/cn";
import { APP_NAME } from "@/lib/constants";
import { getMarketSessionState, SESSION_META } from "@/lib/session";
import { useUIStore } from "@/state/uiStore";
import { useAuth } from "./auth";
import { useLogout } from "@/api/hooks/auth";
import { PRIMARY_NAV, OPS_NAV, SETTINGS_NAV } from "./nav";
import { CommandPalette } from "./CommandPalette";
import { MobileNav, CurrentPageName } from "./MobileNav";
import { RouteFallback } from "./RouteFallback";
import { useCancelUnobservedQueriesOnNavigation } from "./navigationCancellation";

const shanghaiTime = (date: Date) =>
  new Intl.DateTimeFormat("zh-CN", {
    timeZone: "Asia/Shanghai",
    hour12: false,
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
  }).format(date);

function statusClockVisible(mql: MediaQueryList | null): boolean {
  const documentVisible = typeof document === "undefined" || document.visibilityState === "visible";
  const desktop = mql?.matches ?? (typeof window === "undefined" || window.innerWidth >= 768);
  return documentVisible && desktop;
}

function StatusClockTicker() {
  const [now, setNow] = useState(() => new Date());
  useEffect(() => {
    const id = window.setInterval(() => setNow(new Date()), 1000);
    return () => window.clearInterval(id);
  }, []);
  const meta = SESSION_META[getMarketSessionState(now)];
  return (
    <div className="hidden items-center gap-sp-2 text-xs md:flex">
      <span
        className={cn("h-2 w-2 rounded-full", meta.live ? "animate-pulse bg-live" : "bg-meta")}
        aria-hidden
      />
      <span className="text-secondary">{meta.label}</span>
      <span className="num tabular-nums text-secondary">{shanghaiTime(now)}</span>
    </div>
  );
}

/** 秒显仅在真实可见桌面挂载；隐藏/390px 时 ticker 整体卸载，interval 与持续 commit 均为 0。 */
export function StatusClock() {
  const [media] = useState<MediaQueryList | null>(() =>
    typeof window !== "undefined" && typeof window.matchMedia === "function"
      ? window.matchMedia("(min-width: 768px)")
      : null,
  );
  const [visible, setVisible] = useState(() => statusClockVisible(media));

  useEffect(() => {
    const sync = () => setVisible(statusClockVisible(media));
    document.addEventListener("visibilitychange", sync);
    media?.addEventListener("change", sync);
    sync();
    return () => {
      document.removeEventListener("visibilitychange", sync);
      media?.removeEventListener("change", sync);
    };
  }, [media]);

  return visible ? <StatusClockTicker /> : null;
}

/** ⌘K 搜索触发(借设计稿样式 `.dc 85`:搜索图标 + 占位 + ⌘K 角标;F1:lg 以下折叠为图标)。 */
function CommandTrigger() {
  const setOpen = useUIStore((s) => s.setCommandOpen);
  return (
    <>
      <button
        type="button"
        onClick={() => setOpen(true)}
        className="hidden h-8 w-48 items-center gap-sp-2 rounded-btn bg-sunken px-sp-3 text-left transition-colors hover:bg-page lg:flex"
      >
        <Search size={14} className="text-meta" aria-hidden />
        <span className="truncate text-xs text-meta">搜代码 / 名称 / 主题</span>
        <span className="num ml-auto rounded-chip border border-line px-sp-1 text-[11px] text-meta">⌘K</span>
      </button>
      <button
        type="button"
        onClick={() => setOpen(true)}
        aria-label="搜索(代码 / 名称 / 主题)"
        className="flex h-8 w-8 shrink-0 items-center justify-center rounded-btn text-secondary transition-colors hover:bg-sunken lg:hidden"
      >
        <Search size={16} aria-hidden />
      </button>
    </>
  );
}

/** 顶栏横向导航页签(`.dc 79` navItems;F1:lg 以下收进 MobileNav 抽屉)。 */
function TopNavTabs() {
  return (
    <nav className="hidden items-center gap-sp-1 lg:flex">
      {PRIMARY_NAV.map((item) => (
        <NavLink
          key={item.id}
          to={item.path}
          end={item.path === "/"}
          title={item.desc}
          className={({ isActive }) =>
            cn(
              "rounded-btn px-sp-3 py-sp-1 text-sm transition-colors",
              isActive
                ? "bg-sunken font-medium text-primary"
                : "text-secondary hover:bg-sunken hover:text-primary",
            )
          }
        >
          {item.label}
        </NavLink>
      ))}
    </nav>
  );
}

/** 头像 → 账户首字母 + 点击登出(接 auth;登出走 401 闭环/守卫跳 login)。 */
function UserMenu() {
  const { user } = useAuth();
  const logout = useLogout();
  const initial = user?.username?.[0]?.toUpperCase() ?? "研";
  return (
    <button
      type="button"
      onClick={() => logout.mutate()}
      disabled={logout.isPending}
      title={user ? `${user.username} · 退出登录` : "退出登录"}
      aria-label="账户 · 退出登录"
      className="flex h-[30px] w-[30px] shrink-0 items-center justify-center rounded-full bg-brand text-xs font-semibold text-on-dark transition-colors hover:bg-brand-hover disabled:opacity-50"
    >
      {initial}
    </button>
  );
}

/** 应用骨架:单条 Apple 磨砂顶栏 + 内容区(1320 居中,无左栏)。对 `.dc 69–95` + PAGESPEC 通用段。 */
export function AppShell() {
  useCancelUnobservedQueriesOnNavigation();
  const { role } = useAuth();
  const isAdmin = (role ?? "").toLowerCase() === "admin";

  return (
    <div className="min-h-screen bg-page text-primary">
      <header className="sticky top-0 z-40 border-b border-hairline bg-frost backdrop-blur-xl backdrop-saturate-150">
        {/* F1(批3):lg 以下顶栏 = logo + 当前页名 + 搜索图标 + 菜单图标 + 头像(主导航/运维入口进抽屉);lg+ 原布局。 */}
        <div className="mx-auto flex h-[52px] max-w-[1320px] items-center gap-sp-3 px-sp-4 lg:gap-sp-5 lg:px-sp-6">
          {/* logo */}
          <div className="flex shrink-0 items-center gap-sp-2">
            <span className="flex h-5 w-5 items-center justify-center rounded-chip bg-dark">
              <span className="h-2 w-2 rounded-full bg-brand" aria-hidden />
            </span>
            <span className="hidden text-[15px] font-semibold tracking-tight sm:inline">{APP_NAME}</span>
          </div>

          <CurrentPageName />
          <TopNavTabs />

          <div className="flex-1" />

          <StatusClock />
          <CommandTrigger />
          {isAdmin ? <NavLink
            to={OPS_NAV.path}
            title={OPS_NAV.label}
            aria-label={OPS_NAV.label}
            className={({ isActive }) =>
              cn(
                "hidden h-8 w-8 shrink-0 items-center justify-center rounded-btn transition-colors lg:flex",
                isActive ? "bg-sunken text-primary" : "text-secondary hover:bg-sunken",
              )
            }
          >
            <OPS_NAV.icon size={17} aria-hidden />
          </NavLink> : null}
          <NavLink
            to={SETTINGS_NAV.path}
            title={SETTINGS_NAV.label}
            aria-label={SETTINGS_NAV.label}
            className={({ isActive }) =>
              cn(
                "hidden h-8 w-8 shrink-0 items-center justify-center rounded-btn transition-colors lg:flex",
                isActive ? "bg-sunken text-primary" : "text-secondary hover:bg-sunken",
              )
            }
          >
            <SETTINGS_NAV.icon size={18} aria-hidden />
          </NavLink>
          <UserMenu />
          <MobileNav />
        </div>
      </header>

      <main className="mx-auto min-h-[calc(100vh-52px)] max-w-[1320px] px-sp-6 py-sp-6">
        <Suspense fallback={<RouteFallback />}>
          <Outlet />
        </Suspense>
      </main>

      <CommandPalette />
    </div>
  );
}
