/* 诊断快照只存在浏览器里：后端没有跨岗位诊断历史接口，
   这里如实把它当作本机记录，不冒充服务端状态，也不写任何示例数据。
   页面每次读取到真实对照结果后，可以追加一条快照用于比较前后变化。 */

import { browserStorage, isRecord, timestamp, type StorageLike } from "./workspace-store.ts";
import type { DiagnosticSnapshot } from "./diagnostics-aggregate.ts";

export const DIAGNOSTIC_SNAPSHOT_KEY = "cr.workspace.diagnostic-snapshots.v1";
export const SNAPSHOT_LIMIT = 30;

function parseSnapshot(value: unknown): DiagnosticSnapshot | null {
  if (!isRecord(value)) return null;
  const at = timestamp(value.at);
  const id = typeof value.id === "string" && value.id.trim() ? value.id : null;
  if (!at || !id) return null;
  const integer = (input: unknown, max: number) =>
    typeof input === "number" && Number.isInteger(input) && input >= 0 && input <= max ? input : null;
  const roles = integer(value.roles, 10000);
  const hits = integer(value.hits, 1000000);
  const gaps = integer(value.gaps, 1000000);
  if (roles === null || hits === null || gaps === null) return null;
  const score = value.score === null ? null : typeof value.score === "number" && Number.isInteger(value.score) && value.score >= 0 && value.score <= 100 ? value.score : null;
  return { id, at, score, roles, hits, gaps, scope: typeof value.scope === "string" ? value.scope.slice(0, 40) : "全部目标" };
}

export function readSnapshots(storage: StorageLike | null = browserStorage()): DiagnosticSnapshot[] {
  if (!storage) return [];
  try {
    const raw = storage.getItem(DIAGNOSTIC_SNAPSHOT_KEY);
    if (!raw) return [];
    const parsed: unknown = JSON.parse(raw);
    if (!Array.isArray(parsed)) return [];
    return parsed
      .map(parseSnapshot)
      .filter((item): item is DiagnosticSnapshot => item !== null)
      .sort((a, b) => Date.parse(b.at) - Date.parse(a.at))
      .slice(0, SNAPSHOT_LIMIT);
  } catch {
    return [];
  }
}

export function writeSnapshots(snapshots: readonly DiagnosticSnapshot[], storage: StorageLike | null = browserStorage()): void {
  if (!storage) return;
  try {
    storage.setItem(DIAGNOSTIC_SNAPSHOT_KEY, JSON.stringify(snapshots.slice(0, SNAPSHOT_LIMIT)));
  } catch {
    // 存储不可用时快照只在本次会话内有效，页面不会因此中断。
  }
}

/* 同一次诊断（分数、命中、待补、范围都一致）不重复写快照：
   否则每次打开页面都会多出一条一模一样的记录。 */
export function appendSnapshot(
  snapshots: readonly DiagnosticSnapshot[],
  next: DiagnosticSnapshot,
  storage: StorageLike | null = browserStorage(),
): DiagnosticSnapshot[] {
  const duplicate = snapshots.some((item) =>
    item.score === next.score && item.hits === next.hits && item.gaps === next.gaps && item.roles === next.roles && item.scope === next.scope);
  if (duplicate) return [...snapshots];
  const merged = [next, ...snapshots].sort((a, b) => Date.parse(b.at) - Date.parse(a.at)).slice(0, SNAPSHOT_LIMIT);
  writeSnapshots(merged, storage);
  return merged;
}
