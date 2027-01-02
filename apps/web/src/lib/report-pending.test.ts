import assert from "node:assert/strict";
import { test } from "node:test";
import { pendingReportMessage } from "./report-pending.ts";

const status = (value: string) => ({
  id: "00000000-0000-4000-8000-000000000001", goal: "准备", status: value,
  current_run_id: null, version: 1, cancel_requested: false, pause_requested: false,
  generation: 1, run_status: value, error_code: null, delivery_recovery: null,
}) as never;

test("pending report copy distinguishes recoverable and terminal states", () => {
  assert.equal(pendingReportMessage(status("retry_wait")).title, "报告等待恢复发布");
  assert.doesNotMatch(pendingReportMessage(status("retry_wait")).detail, /自动重试|再次生成/);
  assert.equal(pendingReportMessage(status("reconciling")).title, "正在核对模型结果");
  assert.equal(pendingReportMessage(status("failed")).title, "这次准备失败了");
  assert.equal(pendingReportMessage(status("cancelled")).title, "这次准备已取消");
});
