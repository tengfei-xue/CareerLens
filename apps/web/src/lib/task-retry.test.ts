import assert from "node:assert/strict";
import test from "node:test";
import { ApiError, fetchResearchStatus, retryFailedTask } from "./research-api.ts";
import { retryView } from "./task-retry-view.ts";

const task = "11111111-1111-4111-8111-111111111111";
const run = "22222222-2222-4222-8222-222222222222";
const nextRun = "33333333-3333-4333-8333-333333333333";
const requestId = "44444444-4444-4444-8444-444444444444";

test("a finished retry shows its result without offering a dead button", () => {
  assert.equal(retryView(false, null), "hidden");
  assert.equal(retryView(false, "已创建第 3 次运行"), "notice");
  assert.equal(retryView(true, null), "action");
  assert.equal(retryView(true, "旧提示"), "action");
});

test("failed task retry posts stable identity and accepts only the next run receipt", async () => {
  const original = globalThis.fetch;
  const calls: Request[] = [];
  globalThis.fetch = async (input, init) => {
    const request = new Request(input, init);
    calls.push(request);
    return Response.json({ task_id: task, run_id: nextRun, generation: 2, version: 12 }, { status: 201 });
  };
  try {
    assert.deepEqual(await retryFailedTask(task, 11, run, requestId), {
      task_id: task,
      run_id: nextRun,
      generation: 2,
      version: 12,
    });
    assert.equal(calls.length, 1);
    assert.equal(calls[0].url, `http://127.0.0.1:8000/v1/research-tasks/${task}/retry`);
    assert.equal(calls[0].method, "POST");
    assert.deepEqual(await calls[0].json(), {
      expected_version: 11,
      expected_run_id: run,
      request_id: requestId,
    });

    for (const version of [0, -1, 1.5, NaN, 2147483648]) {
      await assert.rejects(retryFailedTask(task, version, run, requestId));
    }
    await assert.rejects(retryFailedTask(task, 11, "invalid", requestId));
    assert.equal(calls.length, 1);
  } finally {
    globalThis.fetch = original;
  }
});

test("retry never retries automatically after an uncertain response", async () => {
  const original = globalThis.fetch;
  let calls = 0;
  globalThis.fetch = async () => {
    calls += 1;
    throw new Error("connection lost");
  };
  try {
    await assert.rejects(retryFailedTask(task, 11, run, requestId), /connection lost/);
    assert.equal(calls, 1);
  } finally {
    globalThis.fetch = original;
  }
});

test("retry keeps API errors available to the confirmation UI", async () => {
  const original = globalThis.fetch;
  globalThis.fetch = async () => Response.json(
    { error: { code: "TASK_RETRY_NOT_ALLOWED" } },
    { status: 409 },
  );
  try {
    await assert.rejects(retryFailedTask(task, 11, run, requestId), (error: unknown) =>
      error instanceof ApiError && error.status === 409 && error.code === "TASK_RETRY_NOT_ALLOWED");
  } finally {
    globalThis.fetch = original;
  }
});

test("status exposes retry lineage without requiring it from older fixtures", async () => {
  const original = globalThis.fetch;
  const base = {
    id: task,
    goal: "目标岗位准备",
    status: "failed",
    current_run_id: run,
    version: 11,
    cancel_requested: false,
    pause_requested: false,
    generation: 2,
    parent_run_id: nextRun,
    retry_available: true,
    run_status: "failed",
    error_code: "worker_lost",
    delivery_recovery: null,
  };
  try {
    globalThis.fetch = async () => Response.json(base);
    const status = await fetchResearchStatus(task);
    assert.equal(status.parent_run_id, nextRun);
    assert.equal(status.retry_available, true);

    globalThis.fetch = async () => Response.json({ ...base, retry_available: "yes" });
    await assert.rejects(fetchResearchStatus(task), /Invalid response/);

    const { parent_run_id: _parent, retry_available: _retry, ...older } = base;
    globalThis.fetch = async () => Response.json(older);
    assert.equal((await fetchResearchStatus(task)).retry_available, false);
  } finally {
    globalThis.fetch = original;
  }
});
