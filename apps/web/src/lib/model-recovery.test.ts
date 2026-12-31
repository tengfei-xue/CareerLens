import assert from "node:assert/strict";
import test from "node:test";
import { parseModelRecovery, parseRecoveryAttempt, parseRecoveryReceipt } from "./model-recovery.ts";
import { ApiError, fetchModelRecovery, recoverModelPublication } from "./research-api.ts";

const task = "11111111-1111-4111-8111-111111111111";
const run = "22222222-2222-4222-8222-222222222222";
const requestId = "33333333-3333-4333-8333-333333333333";
const event = "44444444-4444-4444-8444-444444444444";
const attempt = { taskId: task, runId: run, requestId, resumeNo: 0 };
const ready = { task_id: task, run_id: run, resume_no: 0, eligible: true, reason: "ready" };
const receipt = { task_id: task, run_id: run, event_id: event, resume_no: 1 };

test("recovery affordance rejects mismatched identity and contradictory eligibility", () => {
  assert.deepEqual(parseModelRecovery(ready, task), ready);
  for (const patch of [{ task_id: run }, { run_id: null }, { resume_no: true },
    { resume_no: -1 }, { eligible: false }, { reason: "unknown" }, { reason: "result_unknown" }])
    assert.throws(() => parseModelRecovery({ ...ready, ...patch }, task));
  assert.equal(parseModelRecovery({ ...ready, eligible: false, reason: "result_unknown" }, task).eligible, false);
});

test("persisted recovery attempt retains the original run and generation", () => {
  assert.deepEqual(parseRecoveryAttempt(JSON.parse(JSON.stringify(attempt)), task), attempt);
  for (const patch of [{ taskId: run }, { runId: "invalid" }, { requestId: null },
    { resumeNo: -1 }, { resumeNo: true }, { resumeNo: 2147483647 }])
    assert.throws(() => parseRecoveryAttempt({ ...attempt, ...patch }, task));
});

test("only a receipt for the submitted task, run and next generation confirms recovery", () => {
  assert.deepEqual(parseRecoveryReceipt(receipt, attempt), receipt);
  for (const patch of [{ task_id: run }, { run_id: task }, { event_id: "invalid" },
    { resume_no: 0 }, { resume_no: 2 }, { resume_no: true }])
    assert.throws(() => parseRecoveryReceipt({ ...receipt, ...patch }, attempt));
});

test("recovery uses a dedicated endpoint and retained request; no automatic write retry", async () => {
  const original = globalThis.fetch;
  const calls: Request[] = [];
  globalThis.fetch = async (input, init) => {
    const req = new Request(input, init); calls.push(req);
    return Response.json(req.method === "POST" ? receipt : ready);
  };
  try {
    assert.deepEqual(await fetchModelRecovery(task), ready);
    assert.deepEqual(await recoverModelPublication(attempt), receipt);
    assert.equal(calls[1].url, `http://127.0.0.1:8000/v1/research-tasks/${task}/model-publish-recovery`);
    assert.deepEqual(await calls[1].json(), { run_id: run, request_id: requestId, expected_resume_no: 0 });
    globalThis.fetch = async (input, init) => { calls.push(new Request(input, init)); throw new Error("lost response"); };
    await assert.rejects(recoverModelPublication(attempt), /lost response/);
    assert.equal(calls.length, 3);
    globalThis.fetch = async () => Response.json({ error: { code: "RESUME_GENERATION_CONFLICT" } }, { status: 409 });
    await assert.rejects(recoverModelPublication(attempt), (error: unknown) => error instanceof ApiError && error.code === "RESUME_GENERATION_CONFLICT");
    globalThis.fetch = async () => Response.json({ ...receipt, run_id: task });
    await assert.rejects(recoverModelPublication(attempt), /Invalid recovery receipt/);
  } finally { globalThis.fetch = original; }
});
