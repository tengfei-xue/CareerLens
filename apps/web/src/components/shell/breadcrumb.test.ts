import assert from "node:assert/strict";
import test from "node:test";
import { getBreadcrumb } from "./breadcrumb.ts";

const labels = (pathname: string) => getBreadcrumb(pathname).map((item) => item.label);

const ROUTED_PATHS = [
  "/",
  "/profile",
  "/roles",
  "/diagnostics",
  "/sources",
  "/preparation",
  "/results",
  "/roles/role-1",
  "/roles/compare",
  "/sources/saved",
  "/research/new",
  "/research/history",
  "/research/task-1",
  "/research/task-1/plan",
  "/research/task-1/report",
  "/research/task-1/recovery",
  "/research/task-1/sources",
  "/settings",
  "/settings/preferences",
  "/settings/account",
  "/settings/privacy",
  "/diagnostics/new",
  "/diagnostics/session-1",
  "/admin/operations",
  "/admin/operations/audit",
  "/admin/operations/connections",
  "/admin/operations/exceptions",
  "/admin/operations/services",
];

test("every routed path yields non-empty breadcrumb labels", () => {
  for (const pathname of ROUTED_PATHS) {
    const crumbs = getBreadcrumb(pathname);
    assert.ok(crumbs.length >= 1, pathname);
    for (const crumb of crumbs) {
      assert.equal(typeof crumb.label, "string", pathname);
      assert.ok(crumb.label.trim().length > 0, pathname);
      assert.ok(crumb.href.length > 0, pathname);
    }
  }
});

test("top level pages render a single crumb", () => {
  assert.deepEqual(labels("/"), ["首页"]);
  assert.deepEqual(labels("/profile"), ["我的背景"]);
  assert.deepEqual(labels("/results"), ["我的报告"]);
});

test("research history is not mistaken for a task detail page", () => {
  assert.deepEqual(labels("/research/history"), ["首页", "准备记录"]);
  assert.deepEqual(labels("/research/new"), ["首页", "开始准备"]);
});

test("task progress pages sit under the preparation list", () => {
  assert.deepEqual(labels("/research/task-1"), ["准备记录", "进度"]);
  assert.deepEqual(labels("/research/task-1/plan"), ["准备记录", "准备方案"]);
  assert.deepEqual(labels("/research/task-1/recovery"), ["准备记录", "中断恢复"]);
});

test("report pages sit under the report list, matching the highlighted sidebar item", () => {
  assert.deepEqual(labels("/research/task-1/report"), ["我的报告", "准备报告"]);
  assert.deepEqual(labels("/research/task-1/sources"), ["我的报告", "引用资料"]);
});

test("section subpages resolve their own parent label", () => {
  assert.deepEqual(labels("/settings"), ["首页", "设置"]);
  assert.deepEqual(labels("/settings/preferences"), ["设置", "使用偏好"]);
  assert.deepEqual(labels("/settings/account"), ["设置", "账户与身份"]);
  assert.deepEqual(labels("/settings/privacy"), ["设置", "数据与隐私"]);
  assert.deepEqual(labels("/diagnostics/new"), ["岗位匹配", "分析新岗位"]);
  assert.deepEqual(labels("/diagnostics/session-1"), ["岗位匹配", "分析结果"]);
  assert.deepEqual(labels("/roles/role-1"), ["目标岗位", "岗位详情"]);
  assert.deepEqual(labels("/roles/compare"), ["目标岗位", "岗位对比"]);
  assert.deepEqual(labels("/sources/saved"), ["我的资料", "我的收藏"]);
});

test("operations pages nest under one parent", () => {
  assert.deepEqual(labels("/admin/operations"), ["运营管理", "运营总览"]);
  assert.deepEqual(labels("/admin/operations/audit"), ["运营管理", "审计日志"]);
  assert.deepEqual(labels("/admin/operations/connections"), ["运营管理", "连接配置"]);
  assert.deepEqual(labels("/admin/operations/exceptions"), ["运营管理", "异常处理"]);
  assert.deepEqual(labels("/admin/operations/services"), ["运营管理", "服务状态"]);
});

test("paths outside the navigation fall back to the workspace crumb", () => {
  assert.deepEqual(labels("/unknown"), ["首页"]);
});
