export type NavItem = { href: string; label: string; icon: string };
export const NEW_PREPARATION: NavItem = { href: "/research/new", label: "新建准备", icon: "plus" };
export const WORKSPACE: NavItem = { href: "/", label: "首页", icon: "overview" };
export const NAV_GROUPS = [
  { label: "求职资料", items: [
    { href: "/profile", label: "个人背景", icon: "person" },
    { href: "/memory", label: "我的经历", icon: "database" },
    { href: "/roles", label: "目标岗位", icon: "briefcase" },
  ] },
  { label: "面试准备", items: [
    { href: "/diagnostics", label: "岗位分析", icon: "search" },
    { href: "/sources", label: "学习资料", icon: "folder" },
    { href: "/research/history", label: "我的准备", icon: "briefcase" },
    { href: "/preparation", label: "练习安排", icon: "clock" },
  ] },
  { label: "结果", items: [
    { href: "/results", label: "面试报告", icon: "file" },
  ] },
];
export const SETTINGS: NavItem = { href: "/settings", label: "设置", icon: "gear" };
export const PRIMARY_NAV = [NEW_PREPARATION, WORKSPACE, ...NAV_GROUPS.flatMap((group) => group.items), SETTINGS];

export function currentNavItem(pathname: string, pendingPlanPath?: string | null): NavItem | undefined {
  if (pathname === "/research/new" || (pathname === pendingPlanPath && /^\/research\/[^/]+\/plan$/.test(pathname))) return NEW_PREPARATION;
  if (/^\/research\/[^/]+\/(report|sources)(\/|$)/.test(pathname) || pathname === "/results") {
    return PRIMARY_NAV.find((item) => item.href === "/results");
  }
  if (pathname === "/research/history" || /^\/research\/[^/]+(\/|$)/.test(pathname)) {
    return PRIMARY_NAV.find((item) => item.href === "/research/history");
  }
  return PRIMARY_NAV.find((item) => item.href === pathname || (item.href !== "/" && pathname.startsWith(`${item.href}/`)));
}
