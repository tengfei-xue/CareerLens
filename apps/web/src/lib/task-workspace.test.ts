import assert from "node:assert/strict";
import test from "node:test";
import { hasPendingTaskQuestions, taskPlanState, taskResultNavigation } from "./task-workspace.ts";
import type { TaskInteraction } from "./task-interaction.ts";
import type { ModelPlan, ProfilePlan } from "./research-api.ts";

// Deliberately narrow projection fixtures: these helpers inspect identity/status only.
const profile = (status: string, id = "task") => ({ task_id: id, snapshot: { plan: { status } } }) as ProfilePlan;
const model = (status: string, id = "task") => ({ task_id: id, snapshot: { plan: { status } } }) as ModelPlan;
test("plan confirmation is derived from matching plan data, never the task's waiting/running state", () => {
  assert.equal(taskPlanState("task", null, null), "unknown");
  assert.equal(taskPlanState("task", profile("pending_confirmation"), null), "pending_confirmation");
  assert.equal(taskPlanState("task", null, model("confirmed")), "confirmed");
  assert.equal(taskPlanState("task", profile("rejected"), model("confirmed")), "rejected");
  assert.equal(taskPlanState("task", profile("confirmed", "other"), model("rejected", "other")), "unknown");
});
test("result links stay disabled without known report eligibility and explain when they become available", () => {
  assert.equal(taskResultNavigation(false).disabled, true);
  assert.match(taskResultNavigation(false).reason!, /完成或部分完成/);
  assert.deepEqual(taskResultNavigation(true), { disabled: false, reason: undefined });
});
test("waiting for answers requires current task, run, version and unsubmitted questions", () => {
  const status = { status: "waiting_user", current_run_id: "run", version: 4 };
  const view = { task_id: "task", run_id: "run", task_version: 4, available: true,
    interaction: { submitted_at: null } } as TaskInteraction;
  assert.equal(hasPendingTaskQuestions("task", status, view), true);
  for (const value of [null, { ...view, task_id: "other" }, { ...view, run_id: "old" },
    { ...view, task_version: 3 }, { ...view, available: false }, { ...view, interaction: null },
    { ...view, interaction: { ...view.interaction!, submitted_at: "2026-11-18T02:00:00Z" } }]) {
    assert.equal(hasPendingTaskQuestions("task", status, value), false);
  }
  assert.equal(hasPendingTaskQuestions("task", { ...status, status: "queued" }, view), false);
});
