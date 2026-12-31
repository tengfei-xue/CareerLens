import assert from "node:assert/strict";
import { test } from "node:test";
import { joinPreference, splitPreference, togglePreference } from "./job-preference.ts";

test("多选城市按分隔符拆分并保留全部城市", () => {
  assert.deepEqual(splitPreference("杭州、上海、深圳"), ["杭州", "上海", "深圳"]);
  assert.deepEqual(splitPreference("杭州，上海,深圳"), ["杭州", "上海", "深圳"]);
  assert.deepEqual(splitPreference("杭州/上海"), ["杭州", "上海"]);
});

test("拆分后回写可以原样还原多选值", () => {
  for (const value of ["杭州", "杭州、上海", "杭州、上海、深圳、北京"]) {
    assert.equal(joinPreference(splitPreference(value)), value, value);
  }
});

test("空值与多余空白不会产出空选项", () => {
  assert.deepEqual(splitPreference(""), []);
  assert.deepEqual(splitPreference("   "), []);
  assert.equal(joinPreference([]), "");
  assert.equal(joinPreference(["  ", ""]), "");
});

test("回写会去重且不改变顺序", () => {
  assert.equal(joinPreference(["上海", "杭州", "上海"]), "上海、杭州");
});

test("多选勾选与取消只影响当前选项", () => {
  assert.deepEqual(togglePreference([], "杭州", true), ["杭州"]);
  assert.deepEqual(togglePreference(["杭州"], "上海", true), ["杭州", "上海"]);
  assert.deepEqual(togglePreference(["杭州", "上海"], "杭州", false), ["上海"]);
  assert.deepEqual(togglePreference(["杭州"], "杭州", true), ["杭州"]);
});
