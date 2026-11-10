import {
  ApiError, fetchModelPlan, fetchResearchReport, fetchResearchStatus,
  type ModelPlan, type ResearchReport, type ResearchStatus,
} from "./research-api.ts";

const TERMINAL_STATUSES = new Set(["succeeded", "partial", "failed", "cancelled", "paused", "reconciling"]);

export function isTerminalStatus(value: string): boolean {
  return TERMINAL_STATUSES.has(value);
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
