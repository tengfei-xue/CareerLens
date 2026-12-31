import assert from "node:assert/strict";
import { test } from "node:test";
import { goalSubject, remainingGoal } from "./goal-label.ts";

test("固定准备句式只保留岗位名", () => {
  assert.equal(goalSubject("围绕Java 后端工程师整理本次面试准备内容"), "Java 后端工程师");
  assert.equal(goalSubject("  Java 后端工程师  "), "Java 后端工程师");
});

test("标题已包含目标时不再重复显示", () => {
  assert.equal(remainingGoal("围绕Java 后端工程师整理本次面试准备内容", "Java 后端工程师 · 示例招聘"), "");
  assert.equal(remainingGoal("围绕Java 后端工程师整理本次面试准备内容", "Agent 后端工程师"), "Java 后端工程师");
});
