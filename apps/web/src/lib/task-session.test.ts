import assert from "node:assert/strict";
import test from "node:test";

import {
  canSubmitRecoveryTask, clearSessionProfilePlanId, clearSessionTaskId, normalizeTaskId, PROFILE_PLAN_SESSION_KEY,
  readSessionProfilePlanId, readSessionTaskId, saveSessionProfilePlanId, saveSessionTaskId, TASK_SESSION_KEY,
} from "./task-session.ts";

const TASK_ID = "5b0c1f10-0001-4d01-8a01-000000000001";

function storage(initial: string | null = null) {
  const values = new Map<string, string>();
  if (initial !== null) values.set(TASK_SESSION_KEY, initial);
  const calls: string[] = [];
  return {
    calls,
    get value() { return values.get(TASK_SESSION_KEY) ?? null; },
    get planValue() { return values.get(PROFILE_PLAN_SESSION_KEY) ?? null; },
    getItem(key: string) { calls.push(`get:${key}`); return values.get(key) ?? null; },
    removeItem(key: string) { calls.push(`remove:${key}`); values.delete(key); },
    setItem(key: string, next: string) { calls.push(`set:${key}`); values.set(key, next); },
  };
}

test("normalizes only valid task UUIDs", () => {
  assert.equal(normalizeTaskId(`  ${TASK_ID.toUpperCase()}  `), TASK_ID);
  assert.equal(normalizeTaskId("not-a-task-id"), null);
});

test("does not enable recovery before client hydration", () => {
  assert.equal(canSubmitRecoveryTask(false, false, TASK_ID), false);
  assert.equal(canSubmitRecoveryTask(true, false, TASK_ID), true);
  assert.equal(canSubmitRecoveryTask(true, true, TASK_ID), false);
  assert.equal(canSubmitRecoveryTask(true, false, "  "), false);
});

test("reads only valid task IDs from session storage", () => {
  assert.equal(readSessionTaskId(storage(TASK_ID.toUpperCase())), TASK_ID);
  assert.equal(readSessionTaskId(storage("invalid")), null);
  assert.equal(readSessionTaskId({
    getItem() { throw new Error("blocked"); },
    removeItem() {},
    setItem() {},
  }), null);
});

test("saves normalized task IDs and ignores invalid values", () => {
  const session = storage();
  saveSessionTaskId(TASK_ID.toUpperCase(), session);
  assert.equal(session.value, TASK_ID);
  assert.deepEqual(session.calls, [`remove:${PROFILE_PLAN_SESSION_KEY}`, `set:${TASK_SESSION_KEY}`]);

  const invalid = storage();
  saveSessionTaskId("invalid", invalid);
  assert.equal(invalid.calls.length, 0);
});

test("clears the persisted task ID and tolerates blocked storage", () => {
  const session = storage(TASK_ID);
  clearSessionTaskId(session);
  assert.equal(session.value, null);
  assert.deepEqual(session.calls, [`remove:${TASK_SESSION_KEY}`]);

  assert.doesNotThrow(() => clearSessionTaskId({
    getItem() { return null; },
    removeItem() { throw new Error("blocked"); },
    setItem() {},
  }));
});

test("persists a separate profile-plan ID for pending-plan recovery", () => {
  const session = storage();
  saveSessionProfilePlanId(TASK_ID.toUpperCase(), session);
  assert.equal(session.planValue, TASK_ID);
  assert.deepEqual(session.calls, [`remove:${TASK_SESSION_KEY}`, `set:${PROFILE_PLAN_SESSION_KEY}`]);
  assert.equal(readSessionProfilePlanId(session), TASK_ID);
  clearSessionProfilePlanId(session);
  assert.equal(session.planValue, null);
  assert.deepEqual(session.calls, [
    `remove:${TASK_SESSION_KEY}`,
    `set:${PROFILE_PLAN_SESSION_KEY}`,
    `get:${PROFILE_PLAN_SESSION_KEY}`,
    `remove:${PROFILE_PLAN_SESSION_KEY}`,
  ]);
});

test("keeps only one current task or pending plan in the tab session", () => {
  const session = storage(TASK_ID);
  saveSessionProfilePlanId(TASK_ID, session);
  assert.equal(session.value, null);
  assert.equal(session.planValue, TASK_ID);
  saveSessionTaskId("8b0c1f10-0001-4d01-8a01-000000000002", session);
  assert.equal(session.value, "8b0c1f10-0001-4d01-8a01-000000000002");
  assert.equal(session.planValue, null);
});
