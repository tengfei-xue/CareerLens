import assert from "node:assert/strict";
import test from "node:test";
import { ApiError, controlResearchTask, fetchResearchStatus, resumeResearchTask } from "./research-api.ts";

test("resume posts only the displayed version to the separate endpoint without automatic retry", async () => {
  const original = globalThis.fetch;
  const requests: Request[] = [];
  globalThis.fetch = async (input, init) => { requests.push(new Request(input, init)); return new Response(null, { status: 204 }); };
  try {
    await resumeResearchTask("task-1", 8);
    assert.equal(requests[0].url, "http://127.0.0.1:8000/v1/research-tasks/task-1/resume");
    assert.equal(requests[0].method, "POST");
    assert.deepEqual(await requests[0].json(), { expected_version: 8 });
    for (const version of [0, -1, 1.5, NaN, 2147483648]) await assert.rejects(resumeResearchTask("task-1", version));
    assert.equal(requests.length, 1);
    globalThis.fetch = async (input, init) => { requests.push(new Request(input, init)); throw new Error("connection lost"); };
    await assert.rejects(resumeResearchTask("task-1", 8), /connection lost/);
    assert.equal(requests.length, 2);
  } finally { globalThis.fetch = original; }
});

test("task controls post the displayed version once and accept empty 204", async () => {
  const original = globalThis.fetch;
  const requests: Request[] = [];
  globalThis.fetch = async (input, init) => { requests.push(new Request(input, init)); return new Response(null, { status: 204 }); };
  try {
    await controlResearchTask("task-1", "pause", 7);
    assert.equal(requests.length, 1);
    assert.equal(requests[0].url, "http://127.0.0.1:8000/v1/research-tasks/task-1/control");
    assert.equal(requests[0].method, "POST");
    assert.deepEqual(await requests[0].json(), { action: "pause", expected_version: 7 });
    for (const version of [0, -1, 1.5, NaN, 2147483648]) await assert.rejects(controlResearchTask("task-1", "cancel", version));
    assert.equal(requests.length, 1);
    globalThis.fetch = async () => Response.json({ error: { code: "TASK_VERSION_CONFLICT" } }, { status: 409 });
    await assert.rejects(controlResearchTask("task-1", "cancel", 7), (e: unknown) => e instanceof ApiError && e.status === 409 && e.code === "TASK_VERSION_CONFLICT");
  } finally { globalThis.fetch = original; }
});

test("status for another task cannot become the source of a control action", async () => {
  const original = globalThis.fetch;
  globalThis.fetch = async () => Response.json({ id: "other-task", goal: "goal", status: "running",
    current_run_id: "run-1", version: 3, cancel_requested: false, pause_requested: false,
    generation: 1, run_status: "running", error_code: null, delivery_recovery: null });
  try { await assert.rejects(fetchResearchStatus("task-1"), /Invalid response/); }
  finally { globalThis.fetch = original; }
});
