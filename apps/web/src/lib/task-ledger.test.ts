import assert from "node:assert/strict";
import { test } from "node:test";
import { LEDGER_KEY, LEDGER_LIMIT, clearLedger, forgetTask, readLedger, recordTask } from "./task-ledger.ts";
import type { StorageLike } from "./workspace-store.ts";

const TASK_A = "11111111-1111-4111-8111-111111111111";
const TASK_B = "22222222-2222-4222-8222-222222222222";

function memoryStorage(seed: Record<string, string> = {}): StorageLike & { data: Record<string, string> } {
  const data: Record<string, string> = { ...seed };
  return {
    data,
    getItem: (key) => (key in data ? data[key]! : null),
    setItem: (key, value) => {
      data[key] = value;
    },
    removeItem: (key) => {
      delete data[key];
    },
  };
}

test("记录任务并按最近打开时间倒序返回", () => {
  const storage = memoryStorage();
  recordTask({ taskId: TASK_A, kind: "task", goal: "第一个目标" }, storage, new Date("2026-01-01T10:00:00Z"));
  recordTask({ taskId: TASK_B, kind: "plan", goal: "第二个目标" }, storage, new Date("2026-01-02T10:00:00Z"));

  const entries = readLedger(storage);
  assert.deepEqual(entries.map((entry) => entry.taskId), [TASK_B, TASK_A]);
  assert.equal(entries[1]!.goal, "第一个目标");
  assert.equal(entries[0]!.kind, "plan");
});

test("重复记录同一任务时保留首次时间并合并目标", () => {
  const storage = memoryStorage();
  recordTask({ taskId: TASK_A, kind: "plan", goal: "旧目标" }, storage, new Date("2026-01-01T10:00:00Z"));
  recordTask({ taskId: TASK_A, kind: "task", goal: null }, storage, new Date("2026-01-05T10:00:00Z"));

  const entries = readLedger(storage);
  assert.equal(entries.length, 1);
  assert.equal(entries[0]!.firstSeenAt, "2026-01-01T10:00:00.000Z");
  assert.equal(entries[0]!.lastOpenedAt, "2026-01-05T10:00:00.000Z");
  assert.equal(entries[0]!.goal, "旧目标");
  assert.equal(entries[0]!.kind, "task");
});

test("非法任务 ID 不写入记录", () => {
  const storage = memoryStorage();
  recordTask({ taskId: "not-a-uuid", kind: "task", goal: "x" }, storage);
  assert.equal(storage.getItem(LEDGER_KEY), null);
  assert.deepEqual(readLedger(storage), []);
});

test("损坏的本地记录被忽略而不是抛出异常", () => {
  const storage = memoryStorage({ [LEDGER_KEY]: "{not json" });
  assert.deepEqual(readLedger(storage), []);

  storage.setItem(LEDGER_KEY, JSON.stringify([{ taskId: TASK_A }, null, 42, { taskId: TASK_B, kind: "task", firstSeenAt: "nope", lastOpenedAt: "nope" }]));
  assert.deepEqual(readLedger(storage), []);
});

test("记录数量上限生效且保留最近的条目", () => {
  const storage = memoryStorage();
  const ids = Array.from({ length: LEDGER_LIMIT + 5 }, (_, index) => {
    const suffix = String(index).padStart(12, "0");
    return `33333333-3333-4333-8333-${suffix}`;
  });
  ids.forEach((taskId, index) => {
    recordTask({ taskId, kind: "task", goal: `目标 ${index}` }, storage, new Date(Date.UTC(2026, 0, 1, 0, index)));
  });

  const entries = readLedger(storage);
  assert.equal(entries.length, LEDGER_LIMIT);
  assert.equal(entries[0]!.taskId, ids[ids.length - 1]);
});

test("forgetTask 只移除指定任务，clearLedger 清空全部", () => {
  const storage = memoryStorage();
  recordTask({ taskId: TASK_A, kind: "task", goal: "a" }, storage);
  recordTask({ taskId: TASK_B, kind: "task", goal: "b" }, storage);

  assert.deepEqual(forgetTask(TASK_A, storage).map((entry) => entry.taskId), [TASK_B]);
  assert.deepEqual(readLedger(storage).map((entry) => entry.taskId), [TASK_B]);

  assert.deepEqual(clearLedger(storage), []);
  assert.deepEqual(readLedger(storage), []);
});

test("storage 不可用时读取返回空列表且写入不抛错", () => {
  assert.deepEqual(readLedger(null), []);
  assert.deepEqual(recordTask({ taskId: TASK_A, kind: "task", goal: null }, null), []);
});
