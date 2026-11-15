import {
  TASK_ID_PATTERN, browserStorage, isRecord, readList, text, timestamp, writeList, type StorageLike,
} from "./workspace-store.ts";

export const ROLES_KEY = "cr.workspace.roles.v1";
export const ROLES_LIMIT = 24;
export const PENDING_ROLE_KEY = "cr.workspace.pending-role.v1";

export type RoleSnapshot = {
  id: string;
  title: string;
  company: string | null;
  text: string;
  sourceUrl?: string | null;
  updatedAt: string;
};

function safeSourceUrl(value: unknown): string | null {
  const candidate = text(value, 2048);
  if (!candidate) return null;
  try {
    const url = new URL(candidate);
    return (url.protocol === "http:" || url.protocol === "https:") && !url.username && !url.password
      ? url.href
      : null;
  } catch {
    return null;
  }
}

function parseRole(value: unknown): RoleSnapshot | null {
  if (!isRecord(value)) return null;
  const id = typeof value.id === "string" ? value.id.toLowerCase() : "";
  const title = text(value.title, 120);
  const body = typeof value.text === "string" ? value.text.trim() : "";
  const updatedAt = timestamp(value.updatedAt);
  if (!TASK_ID_PATTERN.test(id) || !title || !body || body.length > 12000 || !updatedAt) return null;
  const sourceUrl = safeSourceUrl(value.sourceUrl);
  return { id, title, company: text(value.company, 120), text: body, sourceUrl, updatedAt };
}

export function readRoles(storage: StorageLike | null = browserStorage()): RoleSnapshot[] {
  return readList(storage, ROLES_KEY, parseRole, ROLES_LIMIT)
    .sort((a, b) => Date.parse(b.updatedAt) - Date.parse(a.updatedAt));
}

export function saveRole(
  role: { id?: string; title: string; company?: string | null; text: string; sourceUrl?: string | null },
  storage: StorageLike | null = browserStorage(),
  now: Date = new Date(),
): RoleSnapshot[] {
  const title = role.title.trim();
  const body = role.text.trim();
  if (!storage || !title || title.length > 120 || !body || body.length > 12000) return readRoles(storage);
  const current = readRoles(storage);
  const id = role.id && TASK_ID_PATTERN.test(role.id.toLowerCase()) ? role.id.toLowerCase() : crypto.randomUUID();
  const next: RoleSnapshot = {
    id,
    title,
    company: role.company?.trim() || null,
    text: body,
    sourceUrl: safeSourceUrl(role.sourceUrl),
    updatedAt: now.toISOString(),
  };
  const merged = [next, ...current.filter((item) => item.id !== id)];
  writeList(storage, ROLES_KEY, merged, ROLES_LIMIT);
  return merged;
}

export function deleteRole(id: string, storage: StorageLike | null = browserStorage()): RoleSnapshot[] {
  const target = id.trim().toLowerCase();
  const next = readRoles(storage).filter((item) => item.id !== target);
  writeList(storage, ROLES_KEY, next, ROLES_LIMIT);
  return next;
}

export function clearRoles(storage: StorageLike | null = browserStorage()): RoleSnapshot[] {
  writeList(storage, ROLES_KEY, [], ROLES_LIMIT);
  return [];
}

/** Hand one saved role to the new-research form without copying it into server state. */
export function stageRoleForResearch(role: RoleSnapshot, storage: StorageLike | null = browserStorage()): void {
  if (!storage) return;
  try {
    storage.setItem(PENDING_ROLE_KEY, JSON.stringify({ title: role.title, text: role.text, id: role.id }));
  } catch {
    // Handoff is a convenience; a blocked store must not break the page.
  }
}

export function takeStagedRole(storage: StorageLike | null = browserStorage()): { title: string; text: string; id: string } | null {
  if (!storage) return null;
  try {
    const raw = storage.getItem(PENDING_ROLE_KEY);
    storage.removeItem(PENDING_ROLE_KEY);
    if (!raw) return null;
    const parsed: unknown = JSON.parse(raw);
    if (!isRecord(parsed)) return null;
    const title = text(parsed.title, 120);
    const body = typeof parsed.text === "string" ? parsed.text.trim() : "";
    const id = typeof parsed.id === "string" ? parsed.id.toLowerCase() : "";
    if (!title || !body || body.length > 12000 || !TASK_ID_PATTERN.test(id)) return null;
    return { title, text: body, id };
  } catch {
    return null;
  }
}

/** 原文行切分：只用于逐行完全一致对比，不做语义抽取。 */
export function roleLines(role: RoleSnapshot): string[] {
  return role.text
    .split("\n")
    .map((line) => line.trim())
    .filter((line) => line.length >= 4 && line.length <= 80);
}
