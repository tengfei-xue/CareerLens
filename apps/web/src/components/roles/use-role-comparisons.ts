"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import {
  fetchNowcoderComparison,
  fetchRoleProfileComparison,
  RoleApiError,
  type JobPostingRecommendation,
  type RoleRequirement,
} from "../../lib/roles-api";
import type { ComparisonState } from "../../lib/role-view";

export type ComparisonEntry = {
  state: ComparisonState;
  requirements: RoleRequirement[];
  error: string | null;
};

const PENDING: ComparisonEntry = { state: "loading", requirements: [], error: null };

function failureMessage(cause: unknown): string {
  const messages: Record<string, string> = {
    JOB_POSTING_NOT_FOUND: "这份牛客岗位已过期或不可读取，请更新推荐后再试。",
    JOB_POSTING_VERSION_CONFLICT: "这份牛客岗位内容已更新，请刷新推荐后查看新内容。",
    PROFILE_NOT_FOUND: "还没有个人背景，无法逐条对照岗位要求。",
  };
  if (cause instanceof RoleApiError && cause.code && messages[cause.code]) return messages[cause.code]!;
  if (cause instanceof RoleApiError && cause.status === 404) return "这个岗位已归档或不可用。";
  return "暂时无法读取这个岗位的对照结果，请稍后重试。";
}

const MAX_CONCURRENT = 4;

/* 背景对照按需读取：同一个岗位只发一次请求，最多 4 个并发，
   列表滚动或切换视图不会重复拉取。 */
export function useRoleComparisons() {
  const [entries, setEntries] = useState<Record<string, ComparisonEntry>>({});
  const inflight = useRef(new Set<string>());
  const queue = useRef<Array<() => Promise<void>>>([]);
  const running = useRef(0);
  const mounted = useRef(true);
  const controllers = useRef(new Map<string, AbortController>());

  useEffect(() => {
    mounted.current = true;
    const active = controllers.current;
    return () => {
      mounted.current = false;
      for (const controller of active.values()) controller.abort();
      active.clear();
    };
  }, []);

  const pump = useCallback(() => {
    while (running.current < MAX_CONCURRENT && queue.current.length) {
      const task = queue.current.shift()!;
      running.current += 1;
      void task().finally(() => {
        running.current -= 1;
        pump();
      });
    }
  }, []);

  const ensure = useCallback((key: string, load: (signal: AbortSignal) => Promise<RoleRequirement[]>) => {
    if (inflight.current.has(key)) return;
    inflight.current.add(key);
    setEntries((current) => (current[key] ? current : { ...current, [key]: PENDING }));
    const controller = new AbortController();
    controllers.current.set(key, controller);
    queue.current.push(async () => {
      try {
        const requirements = await load(controller.signal);
        if (!mounted.current || controller.signal.aborted) return;
        setEntries((current) => ({ ...current, [key]: { state: "ready", requirements, error: null } }));
      } catch (cause) {
        if (!mounted.current || controller.signal.aborted) return;
        if (cause instanceof Error && cause.name === "AbortError") return;
        setEntries((current) => ({ ...current, [key]: { state: "failed", requirements: [], error: failureMessage(cause) } }));
      } finally {
        inflight.current.delete(key);
        controllers.current.delete(key);
      }
    });
    pump();
  }, [pump]);

  const ensureSaved = useCallback((roleId: string) => {
    ensure(`saved:${roleId}`, (signal) => fetchRoleProfileComparison(roleId).then((data) => data.requirements));
  }, [ensure]);

  const ensureDiscovery = useCallback((item: JobPostingRecommendation) => {
    ensure(`nowcoder:${item.platform_job_id}`, (signal) =>
      fetchNowcoderComparison(item, signal).then((data) => data.requirements));
  }, [ensure]);

  const entryOf = useCallback((key: string): ComparisonEntry | null => entries[key] ?? null, [entries]);

  /* 重新读取某个岗位的对照结果（失败后重试、岗位原文更新后刷新）。 */
  const reload = useCallback((key: string, load: (signal: AbortSignal) => Promise<RoleRequirement[]>) => {
    const controller = controllers.current.get(key);
    controller?.abort();
    controllers.current.delete(key);
    inflight.current.delete(key);
    setEntries((current) => {
      const next = { ...current };
      delete next[key];
      return next;
    });
    ensure(key, load);
  }, [ensure]);

  const reloadSaved = useCallback((roleId: string) => {
    reload(`saved:${roleId}`, (signal) => fetchRoleProfileComparison(roleId).then((data) => data.requirements));
  }, [reload]);

  const reloadDiscovery = useCallback((item: JobPostingRecommendation) => {
    reload(`nowcoder:${item.platform_job_id}`, (signal) =>
      fetchNowcoderComparison(item, signal).then((data) => data.requirements));
  }, [reload]);

  return { entries, entryOf, ensureSaved, ensureDiscovery, reloadSaved, reloadDiscovery };
}
