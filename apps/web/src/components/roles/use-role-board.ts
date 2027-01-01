"use client";

import { useEffect, useMemo, useRef, useState } from "react";
import { readBoard, writeBoard, type BoardColumn } from "../../lib/role-board-store";
import { boardColumns, fetchBoard, pendingStages, saveBoard, type Board, type BoardChange } from "../../lib/role-progress-api";
import { RoleApiError } from "../../lib/roles-api";
import { retryAfterSessionRace } from "../../lib/session-retry";

export function useRoleBoard(enabled: boolean, roles: { id: string }[] | null, refresh: number, notify: (message: string) => void) {
  const [saved, setSaved] = useState<Board | null>(null);
  const [local, setLocal] = useState<Record<string, BoardColumn>>({});
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState(false);
  const [saving, setSaving] = useState(false);
  const [retry, setRetry] = useState(0);
  const writing = useRef(false);
  const refreshAfterSave = useRef(false);

  useEffect(() => {
    if (!enabled) return;
    let active = true;
    if (writing.current) { refreshAfterSave.current = true; return; }
    setLoading(true);
    setError(false);
    setLocal(readBoard());
    const controller = new AbortController();
    void retryAfterSessionRace(() => fetchBoard(controller.signal)).then((board) => {
      if (active) setSaved(board);
    }).catch(() => {
      if (active) setError(true);
    }).finally(() => { if (active) setLoading(false); });
    return () => { active = false; controller.abort(); };
  }, [enabled, refresh, retry]);

  const board = useMemo(() => boardColumns(saved ?? {}, local), [local, saved]);
  const pending = saved ? pendingStages(saved, local, roles ?? []).slice(0, 500) : [];
  const disabled = loading || error || saving || !saved;
  function reload() { setRetry((value) => value + 1); }

  async function persist(changes: BoardChange[], message: string) {
    if (disabled || writing.current || !changes.length) return;
    writing.current = true;
    setSaving(true);
    try {
      const updated = await saveBoard(changes);
      setSaved((previous) => ({ ...previous, ...updated }));
      const legacy = readBoard();
      if (changes.some(({ roleId }) => legacy[roleId])) {
        for (const { roleId } of changes) delete legacy[roleId];
        writeBoard(legacy);
        setLocal(legacy);
      }
      notify(message);
    } catch (cause) {
      notify(cause instanceof RoleApiError && cause.status === 409
        ? "其他设备已更新岗位进度，正在重新读取。" : "无法确认保存结果，正在重新读取岗位进度。");
      refreshAfterSave.current = true;
    } finally {
      writing.current = false;
      setSaving(false);
      if (refreshAfterSave.current) {
        refreshAfterSave.current = false;
        reload();
      }
    }
  }

  function move(roleId: string, column: BoardColumn) {
    void persist([{ roleId, column, revision: saved?.[roleId]?.revision ?? 0 }], "已移动至「" + column + "」");
  }

  return { board, disabled, error, loading: loading && !saved, reload, move, pending: pending.length,
    sync: () => void persist(pending, "本机进度已同步到账号") };
}
