export type NavItem = { href: string; label: string; icon: string };
export const NEW_PREPARATION: NavItem = { href: "/research/new", label: "开始准备", icon: "plus" };
export const WORKSPACE: NavItem = { href: "/", label: "首页", icon: "overview" };
/* Group labels are visible: a rail of eight unlabelled links reads as one flat
   list, and the user has to guess which ones belong together. */
export const NAV_GROUPS = [
  { label: "我的求职", items: [
    // 按“你 → 岗位 → 资料”排列：先是关于你自己的两页，再是关于岗位的两页，最后是资料。
    { href: "/profile", label: "我的背景", icon: "person" },
    { href: "/memory", label: "我的经历", icon: "layers" },
    { href: "/roles", label: "目标岗位", icon: "briefcase" },
    { href: "/diagnostics", label: "岗位匹配", icon: "target" },
    { href: "/sources", label: "我的资料", icon: "folder" },
  ] },
  { label: "准备进度", items: [
    { href: "/research/history", label: "准备记录", icon: "briefcase" },
    { href: "/results", label: "我的报告", icon: "file" },
    { href: "/preparation", label: "每日安排", icon: "clock" },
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
