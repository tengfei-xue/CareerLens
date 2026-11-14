// Browser-local workspace stores. Every value here is client-owned scratch data:
// it is never sent to the API unless the user submits it through a real form,
// and it must always be presented as "this browser only", never as server state.

export type StorageLike = {
  getItem(key: string): string | null;
  setItem(key: string, value: string): void;
  removeItem(key: string): void;
};

export function browserStorage(): StorageLike | null {
  try {
    return typeof window === "undefined" ? null : window.localStorage;
  } catch {
    return null;
  }
}

export function readList<T>(storage: StorageLike | null, key: string, parse: (value: unknown) => T | null, limit: number): T[] {
  if (!storage) return [];
  try {
    const raw = storage.getItem(key);
    if (!raw) return [];
    const parsed: unknown = JSON.parse(raw);
    if (!Array.isArray(parsed)) return [];
    return parsed.map(parse).filter((item): item is T => item !== null).slice(0, limit);
  } catch {
    return [];
  }
}

export function writeList(storage: StorageLike | null, key: string, value: unknown[], limit: number): void {
  if (!storage) return;
  try {
    storage.setItem(key, JSON.stringify(value.slice(0, limit)));
  } catch {
    // Local scratch storage is a convenience; a blocked store must not break the page.
  }
}

export function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

export function text(value: unknown, max: number): string | null {
  if (typeof value !== "string") return null;
  const trimmed = value.trim();
  return trimmed && trimmed.length <= max ? trimmed : null;
}

export function timestamp(value: unknown): string | null {
  return typeof value === "string" && Number.isFinite(Date.parse(value)) ? value : null;
}

export const TASK_ID_PATTERN = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/;
