import assert from "node:assert/strict";
import test from "node:test";
import { catalogLoadFailure } from "./catalog-load-error.ts";

test("a failed read says what happened and what still works", () => {
  const history = catalogLoadFailure(false);
  assert.match(history.title, /准备记录/);
  assert.match(history.detail, /没有受影响/);
  assert.match(history.detail, /重试读取/);
  assert.match(history.detail, /开始一项新的准备/);

  const results = catalogLoadFailure(true);
  assert.match(results.title, /报告记录/);
  assert.match(results.detail, /没有受影响/);
  assert.match(results.detail, /准备记录/);
  assert.notEqual(history.detail, results.detail);
});

test("the failure copy never claims data was lost", () => {
  for (const resultsOnly of [false, true]) {
    assert.doesNotMatch(catalogLoadFailure(resultsOnly).detail, /丢失|删除|清除/);
  }
});