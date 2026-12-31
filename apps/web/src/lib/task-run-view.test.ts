import assert from "node:assert/strict";
import test from "node:test";
import { backgroundIsStale, elapsedLabel, milestones, taskExplanation, taskView } from "./task-run-view.ts";
import type { ResearchStatus } from "./research-api.ts";

function status(value: string): ResearchStatus {
  return { id: "task", goal: "Java", status: value, current_run_id: "run", version: 1,
    cancel_requested: false, pause_requested: false, generation: 1, run_status: value,
    error_code: value === "failed" ? "network_timeout" : null, delivery_recovery: null };
}

test("one task route renders plan, execution, recovery and completion in place", () => {
  assert.equal(taskView(status("running"), null), "running");
  assert.equal(taskView(status("paused"), null), "paused");
  assert.equal(taskView(status("retry_wait"), null), "recovery");
  assert.equal(taskView(status("failed"), null), "failed");
  assert.equal(taskView(status("succeeded"), null), "completed");
});

test("all execution milestones come from task state without invented percentages", () => {
  assert.deepEqual(milestones("completed").map((item) => item.state), ["done", "done", "done"]);
  assert.equal(milestones("running")[1]?.state, "active");
  assert.equal(milestones("paused")[1]?.state, "paused");
  assert.equal(milestones("failed")[1]?.state, "failed");
  assert.match(taskExplanation(status("failed")).detail, /网络超时/);
});

test("elapsed time uses actual activity timestamps", () => {
  assert.equal(elapsedLabel([
    { seq: 1, run_id: "run", event_type: "running", created_at: "2026-12-21T02:00:00Z" },
    { seq: 2, run_id: "run", event_type: "succeeded", created_at: "2026-12-21T02:01:08Z" },
  ], "run"), "1 分 08 秒");
  assert.equal(elapsedLabel([], "run"), null);
});

test("missing draft or background context never claims a stale background", () => {
  assert.equal(backgroundIsStale(null, null), false);
});

test("a pending plan stays pending even when its task was cancelled", () => {
  const plan = { snapshot: { plan: { status: "pending_confirmation" } } } as Parameters<typeof taskView>[1];
  assert.equal(taskView(status("cancelled"), plan), "plan");
});
