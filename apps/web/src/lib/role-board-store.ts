import { browserStorage, isRecord, text, type StorageLike } from "./workspace-store.ts";

// Older versions kept stages on this device. Only import after explicit confirmation.
export const ROLE_BOARD_KEY = "cr.workspace.role-board.v1";

export type BoardColumn = "关注中" | "准备中" | "已投递";
export const BOARD_COLUMNS: readonly BoardColumn[] = ["关注中", "准备中", "已投递"];

export const DEFAULT_COLUMN: BoardColumn = "关注中";

function parseColumn(value: unknown): BoardColumn | null {
  const column = isRecord(value) ? value.column : value;
  if (!BOARD_COLUMNS.includes(column as BoardColumn)) return null;
  return column as BoardColumn;
}

export function readBoard(storage: StorageLike | null = browserStorage()): Record<string, BoardColumn> {
  if (!storage) return {};
  try {
    const raw = storage.getItem(ROLE_BOARD_KEY);
    if (!raw) return {};
    const parsed: unknown = JSON.parse(raw);
    if (!isRecord(parsed)) return {};
    const out: Record<string, BoardColumn> = {};
    for (const [key, value] of Object.entries(parsed)) {
      if (!text(key, 200)) continue;
      const column = parseColumn(value);
      if (column) out[key] = column;
    }
    return out;
  } catch {
    return {};
  }
}

export function writeBoard(state: Record<string, BoardColumn>, storage: StorageLike | null = browserStorage()): void {
  if (!storage) return;
  try {
    storage.setItem(ROLE_BOARD_KEY, JSON.stringify(state));
  } catch {
    // 存储不可用时看板状态只在本次会话内有效，页面不会因此中断。
  }
}

export function boardColumnOf(state: Record<string, BoardColumn>, key: string): BoardColumn {
  return state[key] ?? DEFAULT_COLUMN;
}
