"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { ApiError, fetchProfilePlan, fetchResearchStatus, type ProfilePlan, type ResearchStatus } from "../../lib/research-api";
import { readLedger, type LedgerEntry } from "../../lib/task-ledger";

export type TrackedRow = {
  entry: LedgerEntry;
  phase: "loading" | "ok" | "missing" | "error";
  status?: ResearchStatus;
  plan?: ProfilePlan;
  message?: string;
};

function failureMessage(error: unknown): string {
  if (error instanceof ApiError) {
    if (error.status === 404) return "服务端没有这项任务";
    if (error.status === 403) return "请求未通过本地来源保护";
    if (error.status >= 500) return "研究服务暂不可用";
    return `请求失败（${error.status}）`;
  }
  return "网络连接暂不可用";
}

async function loadRow(entry: LedgerEntry): Promise<TrackedRow> {
  try {
    if (entry.kind === "plan") {
      const plan = await fetchProfilePlan(entry.taskId);
      return { entry, phase: "ok", plan };
    }
    const status = await fetchResearchStatus(entry.taskId);
    return { entry, phase: "ok", status };
  } catch (error) {
    const missing = error instanceof ApiError && error.status === 404;
    return { entry, phase: missing ? "missing" : "error", message: failureMessage(error) };
  }
}

/**
 * Reads the browser-local task ledger and asks the API for the live state of each
 * recorded task. Nothing here is invented: a row either has a server response or an
 * explicit missing/unreachable phase.
 */
export function useTrackedTasks(limit = 8) {
  const [rows, setRows] = useState<TrackedRow[]>([]);
  const [ledger, setLedger] = useState<LedgerEntry[]>([]);
  const [loading, setLoading] = useState(true);
  const generation = useRef(0);

  const reload = useCallback(async (entries?: LedgerEntry[]) => {
    const current = ++generation.current;
    const source = (entries ?? readLedger()).slice(0, limit);
    setLedger(source);
    if (!source.length) {
      setRows([]);
      setLoading(false);
      return;
    }
    setRows(source.map((entry) => ({ entry, phase: "loading" as const })));
    setLoading(true);
    const loaded = await Promise.all(source.map(loadRow));
    if (generation.current !== current) return;
    setRows(loaded);
    setLoading(false);
  }, [limit]);

  useEffect(() => {
    void reload();
    return () => {
      generation.current += 1;
    };
  }, [reload]);

  return { rows, ledger, loading, reload, setEntries: (entries: LedgerEntry[]) => void reload(entries) };
}

export function rowStatusValue(row: TrackedRow): string | null {
  if (row.plan) return row.plan.snapshot.plan.status;
  if (row.status) return row.status.status;
  return null;
}

export function rowGoal(row: TrackedRow): string {
  return row.plan?.snapshot.request.goal ?? row.status?.goal ?? row.entry.goal ?? "（未记录目标）";
}

export function rowLink(row: TrackedRow): string {
  if (row.plan && row.plan.snapshot.plan.status === "pending_confirmation") return `/research/${row.entry.taskId}/plan`;
  return `/research/${row.entry.taskId}`;
}
