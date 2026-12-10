export type NavItem = { href: string; label: string; icon: string };
export const NEW_PREPARATION: NavItem = { href: "/research/new", label: "新建面试准备", icon: "plus" };
export const WORKSPACE: NavItem = { href: "/", label: "首页", icon: "overview" };
export const NAV_GROUPS = [
  { label: "我的资料", items: [
    { href: "/profile", label: "简历与经历", icon: "person" },
    { href: "/memory", label: "经历库", icon: "database" },
    { href: "/roles", label: "目标岗位", icon: "briefcase" },
  ] },
  { label: "准备与练习", items: [
    { href: "/diagnostics", label: "岗位分析", icon: "search" },
    { href: "/sources", label: "资料库", icon: "folder" },
    { href: "/research/history", label: "面试准备", icon: "briefcase" },
    { href: "/preparation", label: "每日练习", icon: "clock" },
  ] },
  { label: "结果", items: [
    { href: "/results", label: "我的报告", icon: "file" },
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
