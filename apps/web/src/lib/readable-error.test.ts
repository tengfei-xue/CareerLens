import assert from "node:assert/strict";
import test from "node:test";
import { readableError } from "./readable-error.ts";

test("a read that ran out our own clock reads as a timeout, not as English", () => {
  const timeout = new Error("signal timed out");
  timeout.name = "TimeoutError";
  assert.equal(readableError(timeout), "服务器响应超时，请稍后重试。");
});

test("an engine that reports the timeout as AbortError still reads as a timeout", () => {
  const timeout = new Error("The operation timed out");
  timeout.name = "AbortError";
  assert.equal(readableError(timeout), "服务器响应超时，请稍后重试。");
});

test("a cancelled request is reported as cancelled", () => {
  const cancelled = new Error("The user aborted a request.");
  cancelled.name = "AbortError";
  assert.equal(readableError(cancelled), "操作已取消。");
});

test("a failed fetch is reported as a network problem", () => {
  assert.equal(readableError(new TypeError("Failed to fetch")), "网络连接中断，请检查网络后重试。");
});

test("our own API errors keep the message we wrote for the user", () => {
  class ApiError extends Error {}
  assert.equal(readableError(new ApiError("岗位已保存至当前工作区。")), "岗位已保存至当前工作区。");
});

test("an error without a message falls back instead of showing an empty box", () => {
  assert.equal(readableError(new Error("   ")), "暂时无法完成这次操作，请稍后重试。");
  assert.equal(readableError("not an error", "自定义兜底"), "自定义兜底");
  assert.equal(readableError(undefined), "暂时无法完成这次操作，请稍后重试。");
});
