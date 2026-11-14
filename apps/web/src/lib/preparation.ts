import {
  TASK_ID_PATTERN, browserStorage, isRecord, readList, text, timestamp, writeList, type StorageLike,
} from "./workspace-store.ts";

export const PREPARATION_KEY = "cr.workspace.preparation.v1";
export const PREPARATION_LIMIT = 40;

export type PreparationItem = {
  id: string;
  text: string;
  done: boolean;
  updatedAt: string;
};

function parseItem(value: unknown): PreparationItem | null {
  if (!isRecord(value)) return null;
  const id = typeof value.id === "string" ? value.id.toLowerCase() : "";
  const body = text(value.text, 240);
  const updatedAt = timestamp(value.updatedAt);
  if (!TASK_ID_PATTERN.test(id) || !body || !updatedAt) return null;
  return { id, text: body, done: value.done === true, updatedAt };
}

export function readPreparation(storage: StorageLike | null = browserStorage()): PreparationItem[] {
  return readList(storage, PREPARATION_KEY, parseItem, PREPARATION_LIMIT)
    .sort((a, b) => Number(a.done) - Number(b.done) || Date.parse(b.updatedAt) - Date.parse(a.updatedAt));
}

export function addPreparationItem(
  body: string,
  storage: StorageLike | null = browserStorage(),
  now: Date = new Date(),
): PreparationItem[] {
  const value = body.trim();
  if (!storage || !value || value.length > 240) return readPreparation(storage);
  const next: PreparationItem = { id: crypto.randomUUID(), text: value, done: false, updatedAt: now.toISOString() };
  const merged = [next, ...readPreparation(storage)];
  writeList(storage, PREPARATION_KEY, merged, PREPARATION_LIMIT);
  return sortItems(merged);
}

export function togglePreparationItem(id: string, storage: StorageLike | null = browserStorage(), now: Date = new Date()): PreparationItem[] {
  const target = id.trim().toLowerCase();
  const next = readPreparation(storage).map((item) =>
    item.id === target ? { ...item, done: !item.done, updatedAt: now.toISOString() } : item);
  writeList(storage, PREPARATION_KEY, next, PREPARATION_LIMIT);
  return sortItems(next);
}

export function deletePreparationItem(id: string, storage: StorageLike | null = browserStorage()): PreparationItem[] {
  const target = id.trim().toLowerCase();
  const next = readPreparation(storage).filter((item) => item.id !== target);
  writeList(storage, PREPARATION_KEY, next, PREPARATION_LIMIT);
  return next;
}

export function clearPreparation(storage: StorageLike | null = browserStorage()): PreparationItem[] {
  writeList(storage, PREPARATION_KEY, [], PREPARATION_LIMIT);
  return [];
}

function sortItems(items: PreparationItem[]): PreparationItem[] {
  return [...items].sort((a, b) => Number(a.done) - Number(b.done) || Date.parse(b.updatedAt) - Date.parse(a.updatedAt));
}
