"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { pollDiscoveryRun, type DiscoveryPollOutcome } from "../../lib/job-discovery-poll";
import {
  createJobDiscovery,
  fetchJobDiscovery,
  fetchJobDiscoveryRun,
  RoleApiError,
  type JobDiscoveryPlatform,
  type JobDiscoveryRun,
  type JobPostingRecommendation,
} from "../../lib/roles-api";

export type DiscoveryPhase = "idle" | "loading" | "running" | "done" | "failed" | "timeout";

export type JobDiscoveryState = {
  records: JobPostingRecommendation[];
  comparisonAvailable: boolean;
  phase: DiscoveryPhase;
  /** 状态行文案：只描述真实进度，不预判结果。 */
  message: string;
  error: string | null;
  run: JobDiscoveryRun | null;
  lastSuccessAt: string | null;
  checkedAt: Date | null;
  refresh: () => void;
};

const POLL_TIMEOUT_NOTICE = "查找仍在进行，页面已停止自动等待。可以稍后刷新查看结果。";

function discoveryFailure(code: string | null): string {
  const messages: Record<string, string> = {
    source_unavailable: "牛客公开岗位暂时无法读取。",
    source_timeout: "读取牛客岗位超时。",
    source_rate_limited: "牛客来源请求较频繁，请稍后重试。",
    robots_unavailable: "暂时无法核实牛客页面访问规则。",
    robots_disallowed: "牛客页面规则不允许读取这类内容。",
    invalid_sitemap: "牛客岗位目录暂时无法识别。",
    empty_sitemap: "牛客暂未提供可读取的岗位目录。",
  };
  return code ? messages[code] ?? "这次岗位查找没有完成。" : "这次岗位查找没有完成。";
}

/* 查找进行中时只报用户真正关心的结果，不暴露内部扫描数量。 */
function runningMessage(run: JobDiscoveryRun): string {
  return run.discovered_count > 0
    ? `正在查找最新公开岗位…已找到 ${run.discovered_count} 个`
    : "正在查找最新公开岗位...";
}

const inProgress = (run: JobDiscoveryRun | null) => run !== null && ["queued", "running"].includes(run.status);

/** 岗位发现：读取快照、沿用进行中的查找、必要时发起新查找，并轮询到结束。 */
export function useJobDiscovery({ enabled, target, city }: {
  enabled: boolean;
  target: string;
  city: string;
}): JobDiscoveryState {
  const [platform, setPlatform] = useState<JobDiscoveryPlatform | null>(null);
  const [comparisonAvailable, setComparisonAvailable] = useState(false);
  const [phase, setPhase] = useState<DiscoveryPhase>(enabled ? "loading" : "idle");
  const [message, setMessage] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [run, setRun] = useState<JobDiscoveryRun | null>(null);
  const [checkedAt, setCheckedAt] = useState<Date | null>(null);
  const [attempt, setAttempt] = useState(0);
  const [refreshing, setRefreshing] = useState(false);
  const activeRef = useRef(true);

  useEffect(() => {
    activeRef.current = true;
    return () => { activeRef.current = false; };
  }, []);

  useEffect(() => {
    if (!enabled || !target) {
      setPlatform(null);
      setRun(null);
      setPhase("idle");
      setMessage("");
      setError(null);
      return;
    }
    let active = true;
    const searchCity = city.trim() || null;
    const isActive = () => active && activeRef.current;

    async function poll(runId: string): Promise<DiscoveryPollOutcome> {
      const outcome = await pollDiscoveryRun({
        fetchRun: () => fetchJobDiscoveryRun(runId),
        onRun: (next) => {
          if (!isActive()) return;
          setRun(next);
          setCheckedAt(new Date());
          if (inProgress(next)) {
            setPhase("running");
            setMessage(runningMessage(next));
          }
        },
        isActive,
      });
      if (outcome !== "finished" || !isActive()) return outcome;
      const latest = await fetchJobDiscovery();
      if (!isActive()) return "cancelled";
      const next = latest.platforms.find((item) => item.platform === "nowcoder") ?? null;
      setPlatform(next);
      setComparisonAvailable(latest.comparison_available === true);
      setRun(next?.latest_run ?? null);
      setCheckedAt(new Date());
      return "finished";
    }

    function settle(outcome: DiscoveryPollOutcome) {
      if (!isActive() || outcome === "cancelled") return;
      if (outcome === "timeout") {
        setPhase("timeout");
        setMessage(POLL_TIMEOUT_NOTICE);
        return;
      }
      setPhase("done");
      setMessage("查找已完成，推荐列表已更新");
    }

    async function startCurrentSearch() {
      const started = await createJobDiscovery(target, searchCity);
      if (!isActive()) return;
      setRun(started);
      setPhase("running");
      setMessage(runningMessage(started));
      settle(await poll(started.id));
    }

    async function finishExistingAndRefreshIfStale(existing: JobDiscoveryRun) {
      const outcome = await poll(existing.id);
      if (outcome !== "finished" || !isActive()) {
        settle(outcome);
        return;
      }
      const refreshed = await fetchJobDiscovery();
      if (!isActive()) return;
      const nextPlatform = refreshed.platforms.find((item) => item.platform === "nowcoder") ?? null;
      const finished = nextPlatform?.latest_run ?? null;
      if (finished?.query === target && finished.city === searchCity) {
        settle(outcome);
        return;
      }
      await startCurrentSearch();
    }

    async function load() {
      setPhase("loading");
      setMessage("正在读取岗位推荐...");
      setError(null);
      try {
        const snapshot = await fetchJobDiscovery();
        if (!isActive()) return;
        setComparisonAvailable(snapshot.comparison_available === true);
        const current = snapshot.platforms.find((item) => item.platform === "nowcoder") ?? null;
        setPlatform(current);
        setCheckedAt(new Date());
        const latest = current?.latest_run ?? null;
        setRun(latest);
        if (inProgress(latest) && latest) {
          await finishExistingAndRefreshIfStale(latest);
          return;
        }
        const previousSuccess = current?.last_success_run ?? null;
        const matches = previousSuccess?.query === target && previousSuccess.city === searchCity;
        const recent = matches && previousSuccess !== null &&
          Date.now() - Date.parse(previousSuccess.updated_at) < 24 * 60 * 60 * 1000;
        const latestFailedForCurrentSearch = latest?.query === target && latest.city === searchCity &&
          (latest.status === "failed" || (latest.status === "partial" && latest.discovered_count > 0));
        if (attempt === 0 && (recent || latestFailedForCurrentSearch)) {
          setPhase(latest?.status === "failed" ? "failed" : "done");
          setMessage(latest?.status === "failed" ? discoveryFailure(latest.error_code) : "查找已完成，推荐列表已更新");
          if (latest?.status === "failed") setError(discoveryFailure(latest.error_code));
          return;
        }
        await startCurrentSearch();
      } catch (cause) {
        if (!isActive()) return;
        if (cause instanceof RoleApiError && cause.code === "DISCOVERY_IN_PROGRESS") {
          try {
            const snapshot = await fetchJobDiscovery();
            if (!isActive()) return;
            const current = snapshot.platforms.find((item) => item.platform === "nowcoder") ?? null;
            setPlatform(current);
            setComparisonAvailable(snapshot.comparison_available === true);
            setCheckedAt(new Date());
            const latest = current?.latest_run ?? null;
            setRun(latest);
            if (inProgress(latest) && latest) {
              await finishExistingAndRefreshIfStale(latest);
              return;
            }
          } catch { /* 读不到进行中的查找时，按下面的通用错误处理。 */ }
        }
        setPhase("failed");
        setError("暂时无法读取牛客岗位状态。已保存的岗位仍可使用，你也可以稍后重试或手动添加岗位。");
        setMessage("");
      }
    }

    void load();
    return () => { active = false; };
  }, [enabled, target, city, attempt]);

  /* 「刷新推荐」：有进行中的查找就立刻读一次进度，没有就重新发起一次查找。 */
  const refresh = useCallback(() => {
    if (refreshing) return;
    if (!inProgress(run)) {
      setError(null);
      setAttempt((value) => value + 1);
      return;
    }
    void (async () => {
      setRefreshing(true);
      try {
        const next = await fetchJobDiscoveryRun(run!.id);
        setRun(next);
        setCheckedAt(new Date());
        if (!inProgress(next)) {
          const latest = await fetchJobDiscovery();
          const platform = latest.platforms.find((item) => item.platform === "nowcoder") ?? null;
          setPlatform(platform);
          setComparisonAvailable(latest.comparison_available === true);
          setRun(platform?.latest_run ?? null);
          setPhase("done");
          setMessage("查找已完成，推荐列表已更新");
        }
      } catch {
        setError("暂时无法读取查找进度，请稍后再试。");
      } finally {
        setRefreshing(false);
      }
    })();
  }, [refreshing, run]);

  return {
    records: platform?.records ?? [],
    comparisonAvailable,
    phase: refreshing ? "running" : phase,
    message,
    error,
    run,
    lastSuccessAt: platform?.last_success_at ?? null,
    checkedAt,
    refresh,
  };
}
