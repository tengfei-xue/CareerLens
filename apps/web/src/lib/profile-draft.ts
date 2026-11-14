import {
  TASK_ID_PATTERN, browserStorage, isRecord, readList, text, timestamp, writeList, type StorageLike,
} from "./workspace-store.ts";

export const PROFILE_KEY = "cr.workspace.profile-facts.v1";
export const PROFILE_LIMIT = 24;

export type DraftEvidence = "self_reported" | "insufficient";

export type DraftFact = {
  id: string;
  statement: string;
  evidence: DraftEvidence;
  updatedAt: string;
};

function parseFact(value: unknown): DraftFact | null {
  if (!isRecord(value)) return null;
  const id = typeof value.id === "string" ? value.id.toLowerCase() : "";
  const statement = text(value.statement, 500);
  const evidence = value.evidence === "insufficient" ? "insufficient" : "self_reported";
  const updatedAt = timestamp(value.updatedAt);
  if (!TASK_ID_PATTERN.test(id) || !statement || !updatedAt) return null;
  return { id, statement, evidence, updatedAt };
}

export function readProfileDrafts(storage: StorageLike | null = browserStorage()): DraftFact[] {
  return readList(storage, PROFILE_KEY, parseFact, PROFILE_LIMIT)
    .sort((a, b) => Date.parse(b.updatedAt) - Date.parse(a.updatedAt));
}

export function saveProfileDraft(
  fact: { id?: string; statement: string; evidence: DraftEvidence },
  storage: StorageLike | null = browserStorage(),
  now: Date = new Date(),
): DraftFact[] {
  const statement = fact.statement.trim();
  if (!storage || !statement || statement.length > 500) return readProfileDrafts(storage);
  const current = readProfileDrafts(storage);
  const id = fact.id && TASK_ID_PATTERN.test(fact.id.toLowerCase()) ? fact.id.toLowerCase() : crypto.randomUUID();
  const next: DraftFact = { id, statement, evidence: fact.evidence, updatedAt: now.toISOString() };
  const merged = [next, ...current.filter((item) => item.id !== id)];
  writeList(storage, PROFILE_KEY, merged, PROFILE_LIMIT);
  return merged;
}

export function deleteProfileDraft(id: string, storage: StorageLike | null = browserStorage()): DraftFact[] {
  const target = id.trim().toLowerCase();
  const next = readProfileDrafts(storage).filter((item) => item.id !== target);
  writeList(storage, PROFILE_KEY, next, PROFILE_LIMIT);
  return next;
}

export function clearProfileDrafts(storage: StorageLike | null = browserStorage()): DraftFact[] {
  writeList(storage, PROFILE_KEY, [], PROFILE_LIMIT);
  return [];
}
