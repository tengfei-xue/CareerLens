import assert from "node:assert/strict";
import test from "node:test";
import { isListPath, isListQueryOwned, listQueryKey, navHrefWithListQuery, rememberListQuery, shouldForgetListQuery } from "./list-return.ts";

function memoryStorage() {
  const data = new Map<string, string>();
  return {
    data,
    setItem: (key: string, value: string) => { data.set(key, value); },
    removeItem: (key: string) => { data.delete(key); },
    getItem: (key: string) => data.get(key) ?? null,
  };
}

test("列表页才被识别为可记住筛选的页面", () => {
  assert.equal(isListPath("/research/history"), true);
  assert.equal(isListPath("/results"), true);
  assert.equal(isListPath("/roles"), true);
  // 带查询串的地址也要能认出是列表页
  assert.equal(isListPath("/roles?view=saved&q=%E5%85%A8%E6%A0%88"), true);
  assert.equal(isListPath("/research/history?query=x"), true);
  assert.equal(isListPath("/research/22cc4ebb-22ea-5865-a7a2-6a1b2cfff085/report"), false);
  assert.equal(isListPath("/"), false);
});

test("记住过筛选时，侧栏回到列表带上它", () => {
  assert.equal(navHrefWithListQuery("/research/history", "?query=%E5%85%A8%E6%A0%88"), "/research/history?query=%E5%85%A8%E6%A0%88");
  assert.equal(navHrefWithListQuery("/results", "?status=succeeded"), "/results?status=succeeded");
});

test("没记住筛选时，侧栏链接保持原样", () => {
  assert.equal(navHrefWithListQuery("/research/history", null), "/research/history");
  assert.equal(navHrefWithListQuery("/research/history", ""), "/research/history");
});

test("非列表页不拼查询串", () => {
  assert.equal(navHrefWithListQuery("/profile", "?query=x"), "/profile");
  assert.equal(navHrefWithListQuery("/settings", "?query=x"), "/settings");
});

test("缺少问号的查询串也能拼", () => {
  assert.equal(navHrefWithListQuery("/roles", "archived=1"), "/roles?archived=1");
});

test("存储键按页面区分，互不覆盖", () => {
  assert.notEqual(listQueryKey("/research/history"), listQueryKey("/results"));
});

test("列表页改地址栏后自己同步查询串", () => {
  const storage = memoryStorage();
  rememberListQuery("/research/history?query=%E5%85%A8%E6%A0%88", storage);
  assert.equal(storage.data.get(listQueryKey("/research/history")), "?query=%E5%85%A8%E6%A0%88");
});

test("带视图参数的列表地址也按路径记在同一页名下", () => {
  const storage = memoryStorage();
  rememberListQuery("/roles?view=saved&q=%E5%85%A8%E6%A0%88", storage);
  assert.equal(storage.data.get(listQueryKey("/roles")), "?view=saved&q=%E5%85%A8%E6%A0%88");
});

test("清空筛选后旧记录被删除，不会复活", () => {
  const storage = memoryStorage();
  rememberListQuery("/research/history?query=x", storage);
  rememberListQuery("/research/history", storage);
  assert.equal(storage.data.has(listQueryKey("/research/history")), false);
});

test("非列表页不记任何东西", () => {
  const storage = memoryStorage();
  rememberListQuery("/profile?x=1", storage);
  assert.equal(storage.data.size, 0);
});

test("直接打开没有筛选的列表页时，旧记录作废", () => {
  assert.equal(shouldForgetListQuery("/roles", "", null, false), true);
  assert.equal(shouldForgetListQuery("/research/history", "", null, false), true);
});

test("详情页没有自己的查询串时，旧记录作废", () => {
  assert.equal(shouldForgetListQuery("/research/9/report", "", "/research/history", false), true);
});

test("页面带着查询串时不作废", () => {
  assert.equal(shouldForgetListQuery("/research/9/report", "?history=x", "/research/history", false), false);
  assert.equal(shouldForgetListQuery("/roles", "?q=x", null, false), false);
});

test("页面自己同步过的列表页，外壳不插手", () => {
  assert.equal(shouldForgetListQuery("/roles", "", null, true), false);
  assert.equal(shouldForgetListQuery("/research/history", "", null, true), false);
});

test("列表页同步后会带上自己管理的标记", () => {
  const storage = memoryStorage();
  assert.equal(isListQueryOwned("/roles", storage), false);
  rememberListQuery("/roles?q=x", storage);
  assert.equal(isListQueryOwned("/roles", storage), true);
  assert.equal(isListQueryOwned("/roles?view=saved", storage), true);
  assert.equal(isListQueryOwned("/results", storage), false);
});
