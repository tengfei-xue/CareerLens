export const TASK_SESSION_KEY = "cr.research-task-id";
export const PROFILE_PLAN_SESSION_KEY = "cr.profile-plan-id";

type StorageLike = {
  getItem(key: string): string | null;
  setItem(key: string, value: string): void;
  removeItem(key: string): void;
};

const TASK_ID_PATTERN = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/;

function browserSessionStorage(): StorageLike | null {
  try {
    return typeof window === "undefined" ? null : window.sessionStorage;
  } catch {
    return null;
  }
}

export function normalizeTaskId(value: string): string | null {
  const id = value.trim().toLowerCase();
  return TASK_ID_PATTERN.test(id) ? id : null;
}

export function canSubmitRecoveryTask(hydrated: boolean, busy: boolean, taskId: string): boolean {
  return hydrated && !busy && taskId.trim().length > 0;
}

export function readSessionTaskId(storage: StorageLike | null = browserSessionStorage()): string | null {
  if (!storage) return null;
  try {
    return normalizeTaskId(storage.getItem(TASK_SESSION_KEY) ?? "");
  } catch {
    return null;
  }
}

export function saveSessionTaskId(value: string, storage: StorageLike | null = browserSessionStorage()): void {
  const id = normalizeTaskId(value);
  if (!storage || !id) return;
  clearSessionProfilePlanId(storage);
  try {
    storage.setItem(TASK_SESSION_KEY, id);
  } catch {
    // Session persistence is a recovery convenience, not a task operation.
  }
}

export function clearSessionTaskId(storage: StorageLike | null = browserSessionStorage()): void {
  if (!storage) return;
  try {
    storage.removeItem(TASK_SESSION_KEY);
  } catch {
    // A blocked session store must not block leaving the current task.
  }
}

export function readSessionProfilePlanId(storage: StorageLike | null = browserSessionStorage()): string | null {
  if (!storage) return null;
  try {
    return normalizeTaskId(storage.getItem(PROFILE_PLAN_SESSION_KEY) ?? "");
  } catch {
    return null;
  }
}

export function saveSessionProfilePlanId(value: string, storage: StorageLike | null = browserSessionStorage()): void {
  const id = normalizeTaskId(value);
  if (!storage || !id) return;
  clearSessionTaskId(storage);
  try {
    storage.setItem(PROFILE_PLAN_SESSION_KEY, id);
  } catch {
    // Session persistence is a recovery convenience, not a task operation.
  }
}

export function clearSessionProfilePlanId(storage: StorageLike | null = browserSessionStorage()): void {
  if (!storage) return;
  try {
    storage.removeItem(PROFILE_PLAN_SESSION_KEY);
  } catch {
    // A blocked session store must not block leaving the current plan.
  }
}
