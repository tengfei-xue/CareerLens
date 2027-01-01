"use client";

import { useEffect, useMemo, useRef, useState } from "react";
import { readBoard, writeBoard, type BoardColumn } from "../../lib/role-board-store";
import { boardColumns, fetchBoard, fetchRoleInsights, type RoleInsights, pendingStages, saveBoard, type Board, type BoardChange } from "../../lib/role-progress-api";
import { RoleApiError } from "../../lib/roles-api";
import { retryAfterSessionRace } from "../../lib/session-retry";

export function useRoleBoard(roles: { id: string; source_kind: string }[] | null, refresh: number, notify: (message: string) => void) {
  const [saved, setSaved] = useState<Board | null>(null);
  const [insights, setInsights] = useState<RoleInsights | null>(null);
  const [insightsError, setInsightsError] = useState(false);
  const [reviewRefresh, setReviewRefresh] = useState(0);
  const [local, setLocal] = useState<Record<string, BoardColumn>>({});
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState(false);
  const [saving, setSaving] = useState(false);
  const [retry, setRetry] = useState(0);
  const writing = useRef(false);
  const refreshAfterSave = useRef(false);

  useEffect(() => {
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
  }, [refresh, retry]);

  function refreshInsights() { setReviewRefresh((value) => value + 1); }
  const hasRoles = Boolean(roles?.length);
  useEffect(() => {
    if (!hasRoles) return;
    const controller = new AbortController();
    const { signal } = controller;
    setInsightsError(false);
    void retryAfterSessionRace(() => fetchRoleInsights(signal)).then((value) => {
      if (!signal.aborted) setInsights(value);
    }).catch(() => { if (!signal.aborted) setInsightsError(true); });
    return () => controller.abort();
  }, [hasRoles, refresh, reviewRefresh, retry]);

  const board = useMemo(() => boardColumns(saved ?? {}), [saved]);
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
        for (const { roleId } of changes) {
          if (legacy[roleId] === local[roleId]) delete legacy[roleId];
        }
        writeBoard(legacy);
        setLocal(legacy);
      }
      refreshInsights();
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

  return { board, insights, insightsError, refreshInsights, disabled, error, loading: loading && !saved, reload, move, pending: pending.length,
    sync: () => void persist(pending, "本机进度已同步到账号") };
}
