import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import { isTerminalStatus, taskPollAfterMs } from "./task-polling.ts";

const cases = JSON.parse(
  readFileSync(new URL("../../../../tests/fixtures/task-status-contract.json", import.meta.url), "utf8"),
) as Array<{ status: string; is_terminal: boolean; poll_after_ms: number | null }>;

test("frontend terminal and polling fallbacks match the backend contract fixture", () => {
  for (const item of cases) {
    assert.equal(isTerminalStatus(item.status), item.is_terminal, item.status);
    assert.equal(taskPollAfterMs({ status: item.status }), item.poll_after_ms, item.status);
  }
});
