export type NavItem = { href: string; label: string; icon: string };
export const NEW_PREPARATION: NavItem = { href: "/research/new", label: "新建准备", icon: "plus" };
export const WORKSPACE: NavItem = { href: "/", label: "工作台", icon: "overview" };
export const NAV_GROUPS = [
  { label: "面试准备", items: [
    { href: "/preparation", label: "准备计划", icon: "clock" },
    { href: "/research/history", label: "准备任务", icon: "briefcase" },
    { href: "/results", label: "我的成果", icon: "file" },
  ] },
  { label: "职业资料", items: [
    { href: "/profile", label: "个人背景", icon: "person" },
    { href: "/roles", label: "目标岗位", icon: "briefcase" },
    { href: "/diagnostics", label: "岗位诊断", icon: "search" },
    { href: "/sources", label: "学习资料", icon: "folder" },
    { href: "/memory", label: "长期记忆", icon: "database" },
  ] },
];
export const SETTINGS: NavItem = { href: "/settings", label: "设置", icon: "gear" };
export const PRIMARY_NAV = [NEW_PREPARATION, WORKSPACE, ...NAV_GROUPS.flatMap((group) => group.items), SETTINGS];

export function currentNavItem(pathname: string, pendingPlanPath?: string | null): NavItem | undefined {
  if (pathname === "/research/new" || (pathname === pendingPlanPath && /^\/research\/[^/]+\/plan$/.test(pathname))) return NEW_PREPARATION;
  if (/^\/research\/[^/]+\/(report|sources)(\/|$)/.test(pathname)) {
    return PRIMARY_NAV.find((item) => item.href === "/results");
  }
  if (pathname === "/research/history" || /^\/research\/[^/]+(\/|$)/.test(pathname)) {
    return PRIMARY_NAV.find((item) => item.href === "/research/history");
  }
  return PRIMARY_NAV.find((item) => item.href === pathname || (item.href !== "/" && pathname.startsWith(`${item.href}/`)));
}
