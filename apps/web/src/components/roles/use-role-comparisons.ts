"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  fetchNowcoderComparison,
  type RoleRecord,
  RoleApiError,
  type JobPostingRecommendation,
  type RoleRequirement,
} from "../../lib/roles-api";
import { fetchDiagnosticsAggregate } from "../../lib/diagnostics-api";
import { retryAfterSessionRace } from "../../lib/session-retry";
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

// Saved roles share a single comparison snapshot. Discovery requests are keyed by posting version.
export function useRoleComparisons(roles: RoleRecord[] | null) {
  const [saved, setSaved] = useState<Record<string, ComparisonEntry>>({});
  const [entries, setEntries] = useState<Record<string, ComparisonEntry>>({});
  const requested = useRef(new Map<string, string>());
  const queue = useRef<Array<() => Promise<void>>>([]);
  const running = useRef(0);
  const controllers = useRef(new Map<string, AbortController>());

  useEffect(() => {
    if (!roles?.length) { setSaved({}); return; }
    const controller = new AbortController();
    const { signal } = controller;
    setSaved({});
    void retryAfterSessionRace(() => fetchDiagnosticsAggregate(signal, true)).then((aggregate) => {
      if (signal.aborted) return;
      const rows = new Map(aggregate.roles.map((row) => [row.role_id, row]));
      const next: Record<string, ComparisonEntry> = {};
      for (const role of roles) {
        const row = rows.get(role.id);
        const key = `saved:${role.id}`;
        if (!aggregate.profile_revision) {
          next[key] = { state: "unavailable", requirements: [], error: "还没有个人背景，无法逐条对照岗位要求。" };
        } else if (row?.requirements && row.role_revision === role.revision) {
          next[key] = { state: "ready", requirements: row.requirements, error: null };
        } else {
          next[key] = { state: "failed", requirements: [], error: "岗位已变更，请刷新列表。" };
        }
      }
      setSaved(next);
    }).catch((cause) => {
      if (!signal.aborted) setSaved(Object.fromEntries(roles.map((role) => [`saved:${role.id}`, {
        state: "failed", requirements: [], error: failureMessage(cause),
      }])));
    });
    return () => controller.abort();
  }, [roles]);

  useEffect(() => {
    const active = controllers.current;
    const versions = requested.current;
    return () => {
      for (const controller of active.values()) controller.abort();
      active.clear();
      versions.clear();
      queue.current = [];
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

  const ensureDiscovery = useCallback((item: JobPostingRecommendation) => {
    const key = "nowcoder:" + item.platform_job_id;
    if (requested.current.get(key) === item.fetched_at) return;
    requested.current.set(key, item.fetched_at);
    controllers.current.get(key)?.abort();
    const controller = new AbortController();
    controllers.current.set(key, controller);
    const { signal } = controller;
    setEntries((current) => ({ ...current, [key]: PENDING }));
    queue.current.push(async () => {
      if (signal.aborted) return;
      try {
        const { requirements } = await fetchNowcoderComparison(item, signal);
        if (!signal.aborted) setEntries((current) => ({ ...current, [key]: { state: "ready", requirements, error: null } }));
      } catch (cause) {
        if (!signal.aborted) setEntries((current) => ({ ...current, [key]: { state: "failed", requirements: [], error: failureMessage(cause) } }));
      } finally {
        if (controllers.current.get(key) === controller) controllers.current.delete(key);
      }
    });
    pump();
  }, [pump]);

  return useMemo(() => ({
    entryOf: (key: string): ComparisonEntry | null => saved[key] ?? entries[key] ?? null,
    ensureDiscovery,
  }), [entries, saved, ensureDiscovery]);
}
