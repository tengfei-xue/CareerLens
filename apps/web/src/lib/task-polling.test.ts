import assert from "node:assert/strict";
import test from "node:test";

import { fetchTaskProgress, isCurrentGeneration, isTerminalStatus, loadReportForStatus, shouldLoadTaskReport, shouldResumePolling, startTaskPolling, taskPollAfterMs } from "./task-polling.ts";
import type { ResearchStatus } from "./research-api.ts";

test("only successful or partial tasks are eligible for report reads", () => {
  assert.equal(shouldLoadTaskReport("succeeded"), true);
  assert.equal(shouldLoadTaskReport("partial"), true);
  for (const status of ["failed", "cancelled", "paused", "reconciling", "running"]) {
    assert.equal(shouldLoadTaskReport(status), false, status);
  }
});

test("failed tasks do not call the report reader", async () => {
  let reads = 0;
  const report = await loadReportForStatus("failed", "task-id", async () => {
    reads += 1;
    throw new Error("failed tasks must not read reports");
  });
  assert.equal(report, undefined);
  assert.equal(reads, 0);
});

test("resumes paused polling when restored status has not loaded yet", () => {
  assert.equal(shouldResumePolling(true, null), true);
});

test("resumes paused polling only for non-terminal statuses", () => {
  assert.equal(shouldResumePolling(true, { status: "running" }), true);
  assert.equal(shouldResumePolling(true, { status: "queued" }), true);
  assert.equal(shouldResumePolling(true, { status: "succeeded" }), false);
  assert.equal(shouldResumePolling(true, { status: "partial" }), false);
});

test("does not resume polling while the page remains visible", () => {
  assert.equal(shouldResumePolling(false, null), false);
  assert.equal(shouldResumePolling(false, { status: "running" }), false);
});

test("only statuses with no further automatic transition are terminal", () => {
  for (const status of ["succeeded", "partial", "failed", "cancelled"]) {
    assert.equal(isTerminalStatus(status), true, status);
  }
  for (const status of ["paused", "reconciling", "retry_wait", "running"]) {
    assert.equal(isTerminalStatus(status), false, status);
  }
});

test("poll cadence follows status semantics and backend capability overrides", () => {
  assert.equal(taskPollAfterMs({ status: "running" }), 2500);
  assert.equal(taskPollAfterMs({ status: "paused" }), 15000);
  assert.equal(taskPollAfterMs({ status: "reconciling" }), 10000);
  assert.equal(taskPollAfterMs({ status: "retry_wait" }), 30000);
  assert.equal(taskPollAfterMs({ status: "succeeded" }), null);
  assert.equal(taskPollAfterMs({ status: "paused", poll_after_ms: 4321 }), 4321);
});

test("unmounting during an in-flight poll cannot arm another timer", async () => {
  let release: () => void = () => {};
  const pending = new Promise<void>((resolve) => { release = resolve; });
  let schedules = 0;
  let clears = 0;
  let callback: (() => void) | null = null;
  const stop = startTaskPolling({
    delayMs: 2500,
    load: () => pending,
    schedule: (run) => {
      schedules += 1;
      callback = run;
      return schedules as unknown as ReturnType<typeof setTimeout>;
    },
    clear: () => { clears += 1; },
  });
  assert.equal(schedules, 1);
  callback!();
  await Promise.resolve();
  stop();
  release();
  await pending;
  await Promise.resolve();
  assert.equal(schedules, 1);
  assert.equal(clears, 0);
});

test("run workspace can stop polling without reading the report", async () => {
  let reportReads = 0;
  const status = {
    id: "00000000-0000-4000-8000-000000000000", goal: "synthetic", status: "succeeded",
    current_run_id: "10000000-0000-4000-8000-000000000000", version: 1,
    cancel_requested: false, pause_requested: false, generation: 1,
    run_status: "succeeded", error_code: null, delivery_recovery: null,
  } satisfies ResearchStatus;
  const progress = await fetchTaskProgress(status.id, {
    loadStatus: async () => status,
    includePlan: false,
    includeReport: false,
    loadReport: async () => {
      reportReads += 1;
      throw new Error("run workspace must not read the report");
    },
  });
  assert.equal(progress.terminal, true);
  assert.equal(progress.report, undefined);
  assert.equal(reportReads, 0);
});

test("a manual report retry is discarded once a newer generation starts", async () => {
  // Mirrors the page.tsx retry path: the read starts, then a restore/new task/clear
  // bumps the shared generation, and the late response must be thrown away.
  const generation = { current: 1 };
  const applied: Array<string> = [];
  let release: (value: string) => void = () => {};
  const read = new Promise<string>((resolve) => { release = resolve; });

  const expected = ++generation.current;
  const pending = read.then((value) => {
    if (!isCurrentGeneration(generation.current, expected)) return;
    applied.push(value);
  });

  generation.current += 1;
  release("stale report");
  await pending;

  assert.deepEqual(applied, []);
  assert.equal(isCurrentGeneration(generation.current, 1), false);
  assert.equal(isCurrentGeneration(generation.current, generation.current), true);
});
