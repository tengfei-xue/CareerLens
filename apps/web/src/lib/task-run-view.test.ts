import assert from "node:assert/strict";
import test from "node:test";
import { backgroundIsStale, elapsedLabel, milestones, sameControlTarget, taskExplanation, taskControls, taskView } from "./task-run-view.ts";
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

function taskPlan(runId = "run", taskId = "task", state = "pending_confirmation") {
  return {
    task_id: taskId,
    run_id: runId,
    snapshot: { plan: { status: state } },
  } as Parameters<typeof taskView>[1];
}

test("latest task state outranks a stale pending plan", () => {
  const plan = taskPlan();
  assert.equal(taskView(status("waiting_user"), plan), "plan");
  assert.equal(taskView(status("running"), plan), "running");
  assert.equal(taskView(status("succeeded"), plan), "completed");
  assert.equal(taskView(status("failed"), plan), "failed");
  assert.equal(taskView(status("cancelled"), plan), "failed");
});

test("pending plan must belong to the current task run", () => {
  assert.equal(taskView(status("waiting_user"), taskPlan("older-run")), "running");
  assert.equal(taskView(status("waiting_user"), taskPlan("run", "older-task")), "running");
});

test("confirmed preparation shows questions only while the current run needs answers", () => {
  const plan = taskPlan("run", "task", "confirmed");
  assert.equal(taskView(status("waiting_user"), plan), "questions");
  assert.equal(taskView(status("running"), plan), "running");
  assert.equal(taskView(status("waiting_user"), taskPlan("old", "task", "confirmed")), "running");
  assert.equal(taskView(status("waiting_user"), taskPlan("run", "old", "confirmed")), "running");
});

test("任务控制按服务端能力执行，旧客户端数据回退到已确认的当前方案", () => {
  const paused = status("paused");
  assert.equal(taskControls({ ...paused, available_actions: ["cancel"] }, true).canResume, false);
  assert.equal(taskControls({ ...paused, available_actions: ["resume", "cancel"] }, false).canResume, true);
  assert.equal(taskControls(paused, false).canResume, false);
  const pausing = taskControls({ ...status("running"), pause_requested: true }, false);
  assert.ok(!pausing.canPause && pausing.canCancel && pausing.pending);
  const stopping = taskControls({ ...status("running"), cancel_requested: true }, false);
  assert.ok(!stopping.canPause && !stopping.canCancel && stopping.pending);
});

test("确认框仅能操作打开时的任务、运行和版本", () => {
  const current = status("running");
  assert.ok(sameControlTarget(current, { ...current }));
  for (const change of [{ id: "other" }, { current_run_id: "next" }, { version: 78 }]) {
    assert.ok(!sameControlTarget(current, { ...current, ...change }));
  }
  const failed = { ...status("failed"), retry_available: true };
  assert.ok(taskControls(failed, false).canRetry);
  assert.ok(!taskControls({ ...failed, available_actions: [] }, false).canRetry);
});


test("task route shows the actual recovery step and actionable retrieval failures", () => {
  assert.match(taskExplanation(status("retry_wait")).detail, /核对恢复条件.*确认/);
  assert.match(taskExplanation({ ...status("failed"), error_code: "embedding_api_rejected" }).detail, /模型、接口地址和密钥/);
  assert.match(taskExplanation({ ...status("failed"), error_code: "object_read_unavailable" }).detail, /存储服务/);
  assert.match(taskExplanation({ ...status("failed"), retry_available: true }).detail, /新的运行/);
});

test("legacy drafts without a decision digest rebase only when there are current self-reports", () => {
  const sha = "a".repeat(64);
  const role = { id: "role-a", revision: 1, sha256: sha };
  const draft = { snapshot: { role, profile: { revision: 1, sha256: sha } } } as NonNullable<Parameters<typeof backgroundIsStale>[0]>;
  const context = { role: { ...role, content_sha256: sha }, profile: { revision: 1, content_sha256: sha },
    decisions: [{ is_current: false }], decisions_sha256: sha } as unknown as NonNullable<Parameters<typeof backgroundIsStale>[1]>;
  assert.equal(backgroundIsStale(draft, context), false);
  assert.equal(backgroundIsStale(draft, { ...context, role: { ...context.role, id: "role-b" } }), true);
  context.decisions![0]!.is_current = true;
  assert.equal(backgroundIsStale(draft, context), true);
});
