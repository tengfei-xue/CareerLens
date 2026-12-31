import {
  ApiError, fetchModelPlan, fetchResearchReport, fetchResearchStatus,
  type ModelPlan, type ResearchReport, type ResearchStatus,
} from "./research-api.ts";

const TERMINAL_STATUSES = new Set(["succeeded", "partial", "failed", "cancelled"]);
const FALLBACK_POLL_INTERVALS_MS: Record<string, number> = {
  queued: 2500,
  running: 2500,
  waiting_user: 2500,
  reconciling: 10000,
  paused: 15000,
  retry_wait: 30000,
};

export function isTerminalStatus(value: string | { status: string; is_terminal?: boolean }): boolean {
  if (typeof value !== "string" && typeof value.is_terminal === "boolean") return value.is_terminal;
  const status = typeof value === "string" ? value : value.status;
  return TERMINAL_STATUSES.has(status);
}

export function taskPollAfterMs(
  value: { status: string; is_terminal?: boolean; poll_after_ms?: number | null },
): number | null {
  if (value.poll_after_ms !== undefined) return value.poll_after_ms;
  if (isTerminalStatus(value)) return null;
  return FALLBACK_POLL_INTERVALS_MS[value.status] ?? null;
}

export function isCurrentGeneration(current: number, expected: number): boolean {
  return current === expected;
}

export type ModelPlanLookup =
  | { kind: "available"; plan: ModelPlan }
  | { kind: "unavailable" }
  | { kind: "failed"; error: unknown };

export type TaskProgress = {
  status: ResearchStatus;
  terminal: boolean;
  plan?: ModelPlanLookup;
  report?: ResearchReport;
  error?: unknown;
};

export type TaskProgressLoaders = {
  loadStatus?: (id: string) => Promise<ResearchStatus>;
  loadPlan?: (id: string) => Promise<ModelPlan>;
  loadReport?: (id: string) => Promise<ResearchReport>;
  includePlan?: boolean;
  includeReport?: boolean;
};

export async function loadModelPlanLookup(
  taskId: string,
  loadPlan: (id: string) => Promise<ModelPlan> = fetchModelPlan,
): Promise<ModelPlanLookup> {
  try {
    return { kind: "available", plan: await loadPlan(taskId) };
  } catch (error) {
    if (error instanceof ApiError && error.status === 404) return { kind: "unavailable" };
    return { kind: "failed", error };
  }
}

export async function fetchTaskProgress(
  taskId: string,
  loaders: TaskProgressLoaders = {},
): Promise<TaskProgress> {
  const loadStatus = loaders.loadStatus ?? fetchResearchStatus;
  const loadPlan = loaders.loadPlan ?? fetchModelPlan;
  const loadReport = loaders.loadReport ?? fetchResearchReport;
  const status = await loadStatus(taskId);
  const plan = loaders.includePlan === false
    ? undefined
    : await loadModelPlanLookup(taskId, loadPlan);
  if (!isTerminalStatus(status.status)) return { status, terminal: false, plan };
  if (loaders.includeReport === false) return { status, terminal: true, plan };
  try {
    const report = await loadReportForStatus(status.status, taskId, loadReport);
    return { status, terminal: true, plan, report };
  } catch (error) {
    return { status, terminal: true, plan, error };
  }
}

export function shouldLoadTaskReport(status: string): boolean {
  return status === "succeeded" || status === "partial";
}

export async function loadReportForStatus(
  status: string,
  taskId: string,
  loadReport: (id: string) => Promise<ResearchReport>,
): Promise<ResearchReport | undefined> {
  if (!shouldLoadTaskReport(status)) return undefined;
  return loadReport(taskId);
}

export function shouldResumePolling(pollingPaused: boolean, status: { status: string } | null): boolean {
  return pollingPaused && (!status || !isTerminalStatus(status.status));
}

type PollTimer = ReturnType<typeof setTimeout>;

export type TaskPollingOptions = {
  delayMs: number;
  load: () => Promise<unknown>;
  isHidden?: () => boolean;
  schedule?: (callback: () => void, delayMs: number) => PollTimer;
  clear?: (timer: PollTimer) => void;
};

export function startTaskPolling({
  delayMs,
  load,
  isHidden = () => false,
  schedule = (callback, delay) => setTimeout(callback, delay),
  clear = clearTimeout,
}: TaskPollingOptions): () => void {
  let active = true;
  let timer: PollTimer | null = null;
  let loading = false;

  const arm = () => {
    if (!active || loading) return;
    timer = schedule(() => {
      timer = null;
      void tick();
    }, delayMs);
  };
  const tick = async () => {
    if (!active || loading) return;
    if (!isHidden()) {
      loading = true;
      try {
        await load();
      } finally {
        loading = false;
      }
    }
    arm();
  };

  arm();
  return () => {
    active = false;
    if (timer !== null) clear(timer);
    timer = null;
  };
}
