import { LEDGER_KEY } from "./task-ledger.ts";
import { PROFILE_KEY } from "./profile-draft.ts";
import { PREPARATION_KEY } from "./preparation.ts";
import { ROLE_BOARD_KEY } from "./role-board-store.ts";
import { PENDING_ROLE_KEY, ROLES_KEY } from "./roles.ts";
import { PROFILE_PLAN_SESSION_KEY, TASK_SESSION_KEY } from "./task-session.ts";
import { PREPARATION_SETUP_KEY } from "./preparation-setup.ts";
import type { StorageLike } from "./workspace-store.ts";

export const LOCAL_DATA_GROUPS = [
  { id: "tasks", label: "任务访问记录", local: [LEDGER_KEY], session: [TASK_SESSION_KEY, PROFILE_PLAN_SESSION_KEY, PREPARATION_SETUP_KEY] },
  { id: "profile", label: "旧版背景草稿", local: [PROFILE_KEY], session: [] },
  { id: "roles", label: "旧版岗位与看板进度", local: [ROLES_KEY, PENDING_ROLE_KEY, ROLE_BOARD_KEY], session: [] },
  { id: "preparation", label: "本地准备清单", local: [PREPARATION_KEY], session: [] },
] as const;
export type LocalDataGroup = typeof LOCAL_DATA_GROUPS[number]["id"];
type Stores = { local: StorageLike | null; session: StorageLike | null };

function browserStores(): Stores {
  let local: StorageLike | null = null;
  let session: StorageLike | null = null;
  try { local = window.localStorage; } catch { /* Report unavailable storage below. */ }
  try { session = window.sessionStorage; } catch { /* Report unavailable storage below. */ }
  return { local, session };
}
export function inspectLocalData(stores: Stores = browserStores()): Record<LocalDataGroup, "present" | "empty" | "unavailable"> {
  return Object.fromEntries(LOCAL_DATA_GROUPS.map((group) => {
    try {
      let present = false;
      for (const kind of ["local", "session"] as const) for (const key of group[kind]) {
        if (!stores[kind]) throw new Error("Storage unavailable");
        const raw = stores[kind]!.getItem(key);
        present ||= raw !== null && raw !== "[]";
      }
      return [group.id, present ? "present" : "empty"];
    } catch { return [group.id, "unavailable"]; }
  })) as Record<LocalDataGroup, "present" | "empty" | "unavailable">;
}

/** Clears only named browser drafts, never an origin's whole storage or server data. */
export function clearLocalData(id: LocalDataGroup | "all", stores: Stores = browserStores()): boolean {
  let complete = true;
  for (const group of LOCAL_DATA_GROUPS.filter((entry) => id === "all" || entry.id === id)) {
    for (const kind of ["local", "session"] as const) for (const key of group[kind]) {
      try {
        const storage = stores[kind];
        if (!storage) throw new Error("Storage unavailable");
        storage.removeItem(key);
        if (storage.getItem(key) !== null) complete = false;
      } catch { complete = false; }
    }
  }
  return complete;
}
