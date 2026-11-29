const ROOT_CRUMB = { href: "/", label: "工作台" } as const;

const FIRST_SEGMENT_CRUMBS: Record<string, string> = {
  "/profile": "个人背景",
  "/roles": "目标岗位",
  "/diagnostics": "岗位诊断",
  "/sources": "学习资料",
  "/memory": "长期记忆",
  "/preparation": "准备计划",
  "/results": "我的成果",
} satisfies Record<string, string>;

const SUBPAGE_CRUMBS: Array<{ pattern: RegExp; parent: string; label: string }> = [
  { pattern: /^\/research\/new$/, parent: "/", label: "新建准备" },
  { pattern: /^\/research\/[^/]+\/plan(\/|$)/, parent: "/research/history", label: "方案确认" },
  { pattern: /^\/research\/[^/]+\/report(\/|$)/, parent: "/research/history", label: "成果报告" },
  { pattern: /^\/research\/[^/]+(\/|$)/, parent: "/research/history", label: "准备任务" },
  { pattern: /^\/settings\/account(\/|$)/, parent: "/settings", label: "账户与安全" },
  { pattern: /^\/settings\/privacy(\/|$)/, parent: "/settings", label: "数据与隐私" },
  { pattern: /^\/settings(\/|$)/, parent: "/", label: "设置" },
  { pattern: /^\/diagnostics\/[^/]+(\/|$)/, parent: "/diagnostics", label: "诊断详情" },
];

export function getBreadcrumb(pathname: string): Array<{ href: string; label: string }> {
  const firstSegment = `/${pathname.split("/").filter(Boolean)[0] ?? ""}`;
  const firstLabel = firstSegment === "/" ? ROOT_CRUMB.label : FIRST_SEGMENT_CRUMBS[firstSegment];

  if (firstSegment !== "/research" && firstSegment !== "/settings" && firstLabel) {
    return [{ href: firstSegment, label: firstLabel }];
  }

  const subpage = SUBPAGE_CRUMBS.find((item) => item.pattern.test(pathname));
  if (!subpage) return [ROOT_CRUMB];

  return [
    { href: subpage.parent, label: subpage.parent === "/" ? ROOT_CRUMB.label : FIRST_SEGMENT_CRUMBS[subpage.parent] },
    { href: pathname, label: subpage.label },
  ];
}
