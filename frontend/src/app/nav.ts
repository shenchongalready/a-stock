import {
  LayoutDashboard,
  LineChart,
  Target,
  Wallet,
  Compass,
  BarChart3,
  FlaskConical,
  Settings,
  Wrench,
  type LucideIcon,
} from "lucide-react";

/** 导航单一真相:左导航、⌘K、路由共用(新 IA 8 页,见 FRONTEND_TECHNICAL §3)。 */
export interface NavItem {
  id: string;
  label: string;
  path: string;
  icon: LucideIcon;
  desc: string;
}

/** 7 主项。个股入口指向 /s(列表/搜索),个股详情为 /s/:code。 */
export const PRIMARY_NAV: NavItem[] = [
  { id: "today", label: "今日", path: "/", icon: LayoutDashboard, desc: "盘前摘要 · 待办 · 跳转" },
  { id: "symbol", label: "个股", path: "/s", icon: LineChart, desc: "验证工位 · 行情 · 九段研判" },
  { id: "decision", label: "决策", path: "/decision", icon: Target, desc: "决策卡 · 日志 · 到价 · 偏差" },
  { id: "portfolio", label: "组合", path: "/portfolio", icon: Wallet, desc: "持仓 · 风险 · 估值 · 归因" },
  { id: "discover", label: "发现", path: "/discover", icon: Compass, desc: "选股 · 机会 · 调研发起" },
  { id: "market", label: "市场", path: "/market", icon: BarChart3, desc: "榜单 · 资金 · 新闻 · 事件" },
  { id: "lab", label: "研究", path: "/lab", icon: FlaskConical, desc: "档案库 · 研报 · 回测 · 量化" },
];

/** 个人设置对所有认证用户可见；运维仅 ADMIN 可发现。 */
export const SETTINGS_NAV: NavItem = {
  id: "settings",
  label: "设置",
  path: "/settings",
  icon: Settings,
  desc: "个人 LLM · 登录会话",
};

export const OPS_NAV: NavItem = {
  id: "ops",
  label: "运维",
  path: "/ops",
  icon: Wrench,
  desc: "数据源 · 同步 · 调度 · 审计",
};

export function navigationForRole(role?: string | null): NavItem[] {
  return [...PRIMARY_NAV, SETTINGS_NAV, ...((role ?? "").toLowerCase() === "admin" ? [OPS_NAV] : [])];
}

/** 路径解析需要认识所有合法导航；可见性仍走 navigationForRole。 */
export const ALL_NAV: NavItem[] = [...PRIMARY_NAV, SETTINGS_NAV, OPS_NAV];
