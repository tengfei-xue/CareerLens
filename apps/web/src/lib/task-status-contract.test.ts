import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import { taskControls } from "./task-run-view.ts";
import type { ResearchStatus } from "./research-api.ts";
import { isTerminalStatus, taskPollAfterMs } from "./task-polling.ts";

const cases = JSON.parse(
  readFileSync(new URL("../../../../tests/fixtures/task-status-contract.json", import.meta.url), "utf8"),
) as Array<Pick<ResearchStatus, "status" | "pause_requested" | "cancel_requested" | "retry_available"> & {
  available_actions: string[];
  is_terminal: boolean;
  poll_after_ms: number | null;
}>;

test("frontend terminal and polling fallbacks match the backend contract fixture", () => {
  for (const item of cases) {
    assert.equal(isTerminalStatus(item.status), item.is_terminal, item.status);
    assert.equal(taskPollAfterMs({ status: item.status }), item.poll_after_ms, item.status);
  }
});

test("任务按钮逐项匹配后端的可用操作，包括只读成员和正在暂停的任务", () => {
  for (const item of cases) {
    const controls = taskControls({
      ...item, id: "task", goal: "test", current_run_id: "run", generation: 1,
      version: 1, run_status: item.status, error_code: null, delivery_recovery: null,
    }, true);
    const displayed = { pause: controls.canPause, cancel: controls.canCancel, resume: controls.canResume,
      retry: controls.canRetry, close: controls.canClose };
    for (const [action, shown] of Object.entries(displayed)) {
      assert.equal(shown, item.available_actions.includes(action), item.status + " " + action);
    }
  }
});
