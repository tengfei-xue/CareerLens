type Crumb = { href: string; label: string };

const ROOT_CRUMB: Crumb = { href: "/", label: "首页" };

const LEAF_CRUMBS: Record<string, string> = {
  "/profile": "个人背景",
  "/roles": "目标岗位",
  "/diagnostics": "岗位匹配",
  "/sources": "学习资料",
  "/memory": "我的经历",
  "/preparation": "练习计划",
  "/results": "面试报告",
} satisfies Record<string, string>;

const RESEARCH_PARENT: Crumb = { href: "/research/history", label: "面试准备" };
const OPERATIONS_PARENT: Crumb = { href: "/admin/operations", label: "运营管理" };

interface SubpageRule {
  pattern: RegExp;
  parent: Crumb;
  label: string;
}

// Ordered most-specific first so a section page never falls into a task-id fallback.
const SUBPAGE_RULES: SubpageRule[] = [
  { pattern: /^\/admin\/operations\/audit(\/|$)/, parent: OPERATIONS_PARENT, label: "审计日志" },
  { pattern: /^\/admin\/operations\/connections(\/|$)/, parent: OPERATIONS_PARENT, label: "连接配置" },
  { pattern: /^\/admin\/operations\/exceptions(\/|$)/, parent: OPERATIONS_PARENT, label: "异常处理" },
  { pattern: /^\/admin\/operations\/services(\/|$)/, parent: OPERATIONS_PARENT, label: "服务状态" },
  { pattern: /^\/admin\/operations(\/|$)/, parent: OPERATIONS_PARENT, label: "运营总览" },
  { pattern: /^\/research\/history$/, parent: ROOT_CRUMB, label: "面试准备" },
  { pattern: /^\/research\/new$/, parent: ROOT_CRUMB, label: "新建面试准备" },
  { pattern: /^\/research\/[^/]+\/plan(\/|$)/, parent: RESEARCH_PARENT, label: "确认方案" },
  { pattern: /^\/research\/[^/]+\/report(\/|$)/, parent: RESEARCH_PARENT, label: "面试报告" },
  { pattern: /^\/research\/[^/]+\/recovery(\/|$)/, parent: RESEARCH_PARENT, label: "中断恢复" },
  { pattern: /^\/research\/[^/]+\/sources(\/|$)/, parent: RESEARCH_PARENT, label: "引用资料" },
  { pattern: /^\/research\/[^/]+(\/|$)/, parent: RESEARCH_PARENT, label: "进度" },
  { pattern: /^\/roles\/compare(\/|$)/, parent: { href: "/roles", label: LEAF_CRUMBS["/roles"] }, label: "岗位对比" },
  { pattern: /^\/roles\/[^/]+(\/|$)/, parent: { href: "/roles", label: LEAF_CRUMBS["/roles"] }, label: "岗位详情" },
  { pattern: /^\/sources\/saved(\/|$)/, parent: { href: "/sources", label: LEAF_CRUMBS["/sources"] }, label: "已保存资料" },
  { pattern: /^\/diagnostics\/new(\/|$)/, parent: { href: "/diagnostics", label: LEAF_CRUMBS["/diagnostics"] }, label: "新建分析" },
  { pattern: /^\/diagnostics\/[^/]+(\/|$)/, parent: { href: "/diagnostics", label: LEAF_CRUMBS["/diagnostics"] }, label: "分析详情" },
  { pattern: /^\/settings\/account(\/|$)/, parent: { href: "/settings", label: "设置" }, label: "账户与安全" },
  { pattern: /^\/settings\/privacy(\/|$)/, parent: { href: "/settings", label: "设置" }, label: "数据与隐私" },
  { pattern: /^\/settings\/preferences(\/|$)/, parent: { href: "/settings", label: "设置" }, label: "使用偏好" },
  { pattern: /^\/settings(\/|$)/, parent: ROOT_CRUMB, label: "设置" },
];

export function getBreadcrumb(pathname: string): Crumb[] {
  const firstSegment = `/${pathname.split("/").filter(Boolean)[0] ?? ""}`;
  if (firstSegment === "/") return [ROOT_CRUMB];

  const rule = SUBPAGE_RULES.find((item) => item.pattern.test(pathname));
  if (rule) return [rule.parent, { href: pathname, label: rule.label }];

  const leaf = LEAF_CRUMBS[firstSegment];
  return leaf ? [{ href: firstSegment, label: leaf }] : [ROOT_CRUMB];
}
