import {
  TASK_ID_PATTERN, browserStorage, isRecord, readList, text, timestamp, writeList, type StorageLike,
} from "./workspace-store.ts";

export const LEDGER_KEY = "cr.workspace.ledger.v1";
export const LEDGER_LIMIT = 40;

export type LedgerEntry = {
  taskId: string;
  kind: "task" | "plan";
  goal: string | null;
  firstSeenAt: string;
  lastOpenedAt: string;
};

function parseEntry(value: unknown): LedgerEntry | null {
  if (!isRecord(value)) return null;
  const taskId = typeof value.taskId === "string" ? value.taskId.toLowerCase() : "";
  const kind = value.kind;
  const firstSeenAt = timestamp(value.firstSeenAt);
  const lastOpenedAt = timestamp(value.lastOpenedAt);
  if (!TASK_ID_PATTERN.test(taskId) || (kind !== "task" && kind !== "plan") || !firstSeenAt || !lastOpenedAt) return null;
  return { taskId, kind, goal: text(value.goal, 4000), firstSeenAt, lastOpenedAt };
}

export function readLedger(storage: StorageLike | null = browserStorage()): LedgerEntry[] {
  return readList(storage, LEDGER_KEY, parseEntry, LEDGER_LIMIT)
    .sort((a, b) => Date.parse(b.lastOpenedAt) - Date.parse(a.lastOpenedAt));
}

export function recordTask(entry: {
  taskId: string;
  kind: "task" | "plan";
  goal: string | null;
}, storage: StorageLike | null = browserStorage(), now: Date = new Date()): LedgerEntry[] {
  const taskId = entry.taskId.trim().toLowerCase();
  const current = readLedger(storage);
  if (!storage || !TASK_ID_PATTERN.test(taskId)) return current;
  const existing = current.find((item) => item.taskId === taskId);
  const stamp = now.toISOString();
  const merged: LedgerEntry = {
    taskId,
    kind: entry.kind,
    goal: entry.goal ? entry.goal.slice(0, 4000) : existing?.goal ?? null,
    firstSeenAt: existing?.firstSeenAt ?? stamp,
    lastOpenedAt: stamp,
  };
  const next = [merged, ...current.filter((item) => item.taskId !== taskId)];
  writeList(storage, LEDGER_KEY, next, LEDGER_LIMIT);
  return next;
}

export function forgetTask(taskId: string, storage: StorageLike | null = browserStorage()): LedgerEntry[] {
  const id = taskId.trim().toLowerCase();
  const next = readLedger(storage).filter((item) => item.taskId !== id);
  writeList(storage, LEDGER_KEY, next, LEDGER_LIMIT);
  return next;
}

export function clearLedger(storage: StorageLike | null = browserStorage()): LedgerEntry[] {
  writeList(storage, LEDGER_KEY, [], LEDGER_LIMIT);
  return [];
}
