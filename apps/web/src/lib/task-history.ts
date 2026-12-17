import { normalizeTaskId } from "./task-session.ts";

export type TaskCatalogFilters = {
  query: string;
  status: string;
  roleId: string;
  taskKind: string;
  deliverable: string;
  dateFrom: string;
  dateTo: string;
};

type SearchReader = Pick<URLSearchParams, "get">;

const STATUSES = new Set(["queued", "running", "waiting_user", "paused", "retry_wait", "reconciling", "succeeded", "partial", "failed", "cancelled"]);
const RESULT_STATUSES = new Set(["succeeded", "partial"]);
const TASK_KINDS = new Set(["interview_preparation", "profile_report", "source_research"]);
const DELIVERABLES = new Set(["gap_report", "skill_recommendations", "interview_checklist"]);
const TASK_PATH = /^\/research\/[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}(?:\/(?:plan|report|sources|recovery))?(?:#[A-Za-z0-9_.:-]+)?$/i;
const DATE = /^\d{4}-\d{2}-\d{2}$/;

function read(params: SearchReader | null, key: string): string {
  return params?.get(key)?.trim() ?? "";
}

function option(value: string, values: Set<string>): string {
  return values.has(value) ? value : "";
}

function dateValue(value: string): string {
  if (!DATE.test(value)) return "";
  const parsed = new Date(`${value}T00:00:00Z`);
  return !Number.isNaN(parsed.getTime()) && parsed.toISOString().slice(0, 10) === value ? value : "";
}

function catalogFilters(value: TaskCatalogFilters, resultsOnly: boolean): TaskCatalogFilters {
  const from = dateValue(value.dateFrom);
  const to = dateValue(value.dateTo);
  const validRange = !from || !to || from <= to;
  return {
    query: value.query.trim().slice(0, 200),
    status: option(value.status, resultsOnly ? RESULT_STATUSES : STATUSES),
    roleId: normalizeTaskId(value.roleId) ?? "",
    taskKind: option(value.taskKind, TASK_KINDS),
    deliverable: resultsOnly ? option(value.deliverable, DELIVERABLES) : "",
    dateFrom: validRange ? from : "",
    dateTo: validRange ? to : "",
  };
}

function queryString(value: TaskCatalogFilters, resultsOnly: boolean): string {
  const clean = catalogFilters(value, resultsOnly);
  const params = new URLSearchParams();
  if (clean.query) params.set("query", clean.query);
  if (clean.status) params.set("status", clean.status);
  if (clean.roleId) params.set("role_id", clean.roleId);
  if (clean.taskKind) params.set("task_kind", clean.taskKind);
  if (clean.deliverable) params.set("deliverable", clean.deliverable);
  if (clean.dateFrom) params.set("date_from", clean.dateFrom);
  if (clean.dateTo) params.set("date_to", clean.dateTo);
  return params.toString();
}

export function parseTaskCatalogFilters(params: SearchReader | null, resultsOnly = false): TaskCatalogFilters {
  return catalogFilters({
    query: read(params, "query"),
    status: read(params, "status"),
    roleId: read(params, "role_id"),
    taskKind: read(params, "task_kind"),
    deliverable: read(params, "deliverable"),
    dateFrom: read(params, "date_from"),
    dateTo: read(params, "date_to"),
  }, resultsOnly);
}

export function taskCatalogHref(resultsOnly: boolean, value: TaskCatalogFilters): string {
  const query = queryString(value, resultsOnly);
  return (resultsOnly ? "/results" : "/research/history") + (query ? `?${query}` : "");
}

export function taskHistoryHref(value: TaskCatalogFilters): string {
  return taskCatalogHref(false, value);
}

export function taskHrefWithCatalog(href: string, value: TaskCatalogFilters, resultsOnly = false): string {
  const query = queryString(value, resultsOnly);
  /* 没有筛选时什么都不用带：原来从「我的报告」点进去会得到一个空的 ?results=，
     看起来像漏了参数。 */
  if (!query || !TASK_PATH.test(href)) return href;
  const hashAt = href.indexOf("#");
  const path = hashAt === -1 ? href : href.slice(0, hashAt);
  const hash = hashAt === -1 ? "" : href.slice(hashAt);
  const context = new URLSearchParams({ [resultsOnly ? "results" : "history"]: query });
  return `${path}?${context}${hash}`;
}
