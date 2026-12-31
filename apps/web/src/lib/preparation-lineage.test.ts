import assert from "node:assert/strict";
import test from "node:test";
import { previousPreparationTaskId } from "./preparation-lineage.ts";

const first = "00000000-0000-4000-8000-000000000001";
const second = "00000000-0000-4000-8000-000000000002";

test("previous preparation task is read from the follow-up source", () => {
  assert.equal(previousPreparationTaskId({ snapshot: { followup_task_id: first } }, second), first);
  assert.equal(previousPreparationTaskId({ snapshot: {} }, second), null);
  assert.equal(previousPreparationTaskId({ snapshot: { followup_task_id: "not-a-task-id" } }, second), null);
  assert.equal(previousPreparationTaskId({ snapshot: { followup_task_id: first } }, first), null);
  assert.equal(previousPreparationTaskId(null, second), null);
});
