import assert from "node:assert/strict";
import { test } from "node:test";
import { MEMORY_PAGE_SIZE, memoryPagination } from "./memory-pagination.ts";

test("只有一页时不显示任何翻页控件", () => {
  assert.deepEqual(memoryPagination(0, 2), { hasPrev: false, hasNext: false, hidden: true });
  assert.deepEqual(memoryPagination(0, 0), { hasPrev: false, hasNext: false, hidden: true });
  assert.deepEqual(memoryPagination(0, MEMORY_PAGE_SIZE - 1), { hasPrev: false, hasNext: false, hidden: true });
});

test("满页时给出下一页", () => {
  assert.deepEqual(memoryPagination(0, MEMORY_PAGE_SIZE), { hasPrev: false, hasNext: true, hidden: false });
});

test("翻到后面即使这一页为空也保留上一页", () => {
  assert.deepEqual(memoryPagination(1, 0), { hasPrev: true, hasNext: false, hidden: false });
  assert.deepEqual(memoryPagination(2, MEMORY_PAGE_SIZE), { hasPrev: true, hasNext: true, hidden: false });
});
