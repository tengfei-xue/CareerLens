import assert from "node:assert/strict";
import { test } from "node:test";
import { currentNavItem, NAV_GROUPS, PRIMARY_NAV } from "./navigation.ts";

test("approved navigation separates preparation, tasks and results", () => {
  const routes: Record<string, string> = {
    "/": "首页", "/preparation": "每日安排", "/research/new": "开始准备",
    "/research/abc/plan": "准备记录", "/research/history": "准备记录",
    "/research/abc": "准备记录", "/research/abc/recovery": "准备记录",
    "/research/abc/report": "我的报告", "/research/abc/sources": "我的报告",
    "/results": "我的报告", "/roles/compare": "目标岗位",
    "/roles/11111111-1111-4111-8111-111111111111": "目标岗位",
    "/settings/privacy": "设置", "/sources": "我的资料", "/sources/saved": "我的资料",
    "/diagnostics": "岗位匹配",
    "/diagnostics/new": "岗位匹配", "/diagnostics/session-1": "岗位匹配",
  };
  for (const [route, label] of Object.entries(routes)) assert.equal(currentNavItem(route)?.label, label, route);
  assert.equal(currentNavItem("/admin"), undefined);
  assert.equal(currentNavItem("/profile-other"), undefined);
  assert.equal(new Set(PRIMARY_NAV.map((item) => item.href)).size, PRIMARY_NAV.length);
});

test("我的求职只保留背景、岗位、匹配与资料四项", () => {
  const group = NAV_GROUPS.find((item) => item.label === "我的求职");
  assert.deepEqual(group?.items.map((item) => item.href), ["/profile", "/roles", "/diagnostics", "/sources"]);
  assert.equal(PRIMARY_NAV.some((item) => item.href === "/memory"), false);
  assert.equal(currentNavItem("/memory"), undefined);
});

test("only the current pending plan belongs to new preparation", () => {
  assert.equal(currentNavItem("/research/abc", "/research/abc")?.label, "开始准备");
  assert.equal(currentNavItem("/research/abc/plan", "/research/other/plan")?.label, "准备记录");
  assert.equal(currentNavItem("/research/abc", "/research/abc/plan")?.label, "准备记录");
});
