import assert from "node:assert/strict";
import test from "node:test";
import { summarizeStatus } from "./task-summary.ts";

test("only succeeded and partial tasks offer a report", () => {
  for (const status of ["waiting_user", "queued", "running", "retry_wait", "reconciling", "paused", "failed", "cancelled"]) {
    assert.equal(summarizeStatus(status).hasReport, false, status);
  }
  assert.equal(summarizeStatus("succeeded").hasReport, true);
  assert.equal(summarizeStatus("partial").hasReport, true);
});

test("partial is not described as a full success", () => {
  assert.notEqual(summarizeStatus("partial").headline, summarizeStatus("succeeded").headline);
  assert.match(summarizeStatus("partial").detail, /可用的资料/);
});

test("retry_wait does not promise automatic recovery of a stopped model publication", () => {
  assert.equal(summarizeStatus("retry_wait").headline, "等待恢复处理");
  assert.match(summarizeStatus("retry_wait").detail, /中断处理/);
  assert.doesNotMatch(summarizeStatus("retry_wait").detail, /系统会按计划重试|自动/);
});

test("task status copy follows the interview preparation product language", () => {
  assert.equal(summarizeStatus("running").headline, "正在执行准备");
  assert.equal(summarizeStatus("succeeded").headline, "准备已完成");
  assert.doesNotMatch(summarizeStatus("running").detail, /研究/);
  assert.doesNotMatch(summarizeStatus("failed").detail, /研究/);
});

test("succeeded copy never promises citations that may not exist", () => {
  const summary = summarizeStatus("succeeded");
  assert.doesNotMatch(summary.detail, /引用出处已生成/);
  assert.match(summary.detail, /核对/);
});

test("only queued, running and retry_wait count as still in progress", () => {
  assert.deepEqual(
    ["queued", "running", "retry_wait", "reconciling", "paused", "succeeded"].map((s) => summarizeStatus(s).active),
    [true, true, true, false, false, false],
  );
});

test("unknown and inherited names fall back to an unrecognized state", () => {
  for (const status of ["mystery", "constructor", "__proto__"]) {
    const summary = summarizeStatus(status);
    assert.equal(summary.headline, "状态无法识别");
    assert.equal(summary.hasReport, false);
  }
});
