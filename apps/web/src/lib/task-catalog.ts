import { API_CREDENTIALS, API_ORIGIN } from "./api-credentials.ts";
import { ApiError } from "./research-api.ts";
import type { PreparationDeliverable } from "./roles-api.ts";
import { readFetch } from "./read-retry.ts";

export type CatalogItem = {
  task_id: string; goal: string; status: string; current_run_id: string | null;
  created_at: string; updated_at: string; completed_at: string | null; report_available: boolean;
  task_kind: "interview_preparation" | "profile_report" | "source_research";
  role_id: string | null; role_title: string | null; role_company: string | null;
  deliverables: PreparationDeliverable[]; generation: number | null; report_revision: number | null;
};
export type CatalogPagination = { page: number; page_size: number; total: number; total_pages: number };
export type CatalogPage = { items: CatalogItem[]; next_cursor: string | null; pagination?: CatalogPagination };
const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;
const STATUSES = new Set(["queued", "running", "waiting_user", "paused", "retry_wait", "reconciling", "succeeded", "partial", "failed", "cancelled"]);
const TASK_KINDS = new Set(["interview_preparation", "profile_report", "source_research"]);
const DELIVERABLES = new Set<PreparationDeliverable>(["gap_report", "skill_recommendations", "interview_checklist"]);
function date(value: unknown): value is string { return typeof value === "string" && Number.isFinite(Date.parse(value)); }
function nullableString(value: unknown): value is string | null { return value === null || typeof value === "string"; }

export type OverviewTask = {
  task_id: string; goal: string; status: string; updated_at: string;
  pending_action: "questions" | "review_questions" | "confirmation" | null; report_available: boolean;
};

export type TaskOverview = { report_count?: number; current: OverviewTask | null; waiting: OverviewTask[]; results: OverviewTask[]; blocked: OverviewTask[] };

function isOverviewTask(value: unknown): value is OverviewTask {
  if (!value || typeof value !== "object") return false;
  const row = value as Record<string, unknown>;
  return typeof row.task_id === "string" && UUID.test(row.task_id) &&
    typeof row.goal === "string" && !!row.goal.trim() && typeof row.status === "string" &&
    STATUSES.has(row.status) && date(row.updated_at) && typeof row.report_available === "boolean" &&
    (row.pending_action === null || row.status === "waiting_user" &&
      (row.pending_action === "questions" || row.pending_action === "review_questions" || row.pending_action === "confirmation"));
}

export async function fetchTaskOverview(signal: AbortSignal): Promise<TaskOverview> {
  const response = await readFetch(`${API_ORIGIN}/v1/research-tasks/overview`, {
    cache: "no-store", credentials: API_CREDENTIALS,
  }, { signal });
  if (!response.ok) throw new ApiError(response.status);
  const data = await response.json();
  if (!data || (data.current !== null && !isOverviewTask(data.current)) ||
      !Array.isArray(data.waiting) || data.waiting.length > 8 ||
      !data.waiting.every((row: unknown) => isOverviewTask(row) && row.pending_action !== null) ||
      !Array.isArray(data.results) || data.results.length > 3 ||
      (data.report_count !== undefined && (!Number.isSafeInteger(data.report_count) || data.report_count < data.results.length)) ||
      !data.results.every((row: unknown) => isOverviewTask(row) && row.report_available &&
        (row.status === "succeeded" || row.status === "partial")) ||
      !Array.isArray(data.blocked) || data.blocked.length > 5 ||
      !data.blocked.every((row: unknown) => isOverviewTask(row) &&
        (row.status === "reconciling" || row.status === "retry_wait"))) throw new Error("Invalid task overview");
  return data;
}

export async function fetchTaskCatalog({ resultsOnly = false, limit = 20, cursor, page, query = "", status = "", roleId,
  taskKind, deliverable, dateFrom, dateTo, timezone = "Asia/Shanghai", signal }: {
  limit?: number; page?: number;
  resultsOnly?: boolean; cursor?: string; query?: string; status?: string; roleId?: string;
  taskKind?: CatalogItem["task_kind"] | ""; deliverable?: PreparationDeliverable | "";
  dateFrom?: string; dateTo?: string; timezone?: string; signal?: AbortSignal;
} = {}): Promise<CatalogPage> {
  if (!Number.isInteger(limit) || limit < 1 || limit > 100) throw new Error("Invalid task catalog limit");
  if (page !== undefined && (!Number.isInteger(page) || page < 1 || cursor)) throw new Error("Invalid task catalog page");
  const params = new URLSearchParams({ limit: String(limit) });
  if (cursor) params.set("cursor", cursor);
  if (page !== undefined) { params.set("page", String(page)); params.set("page_size", String(limit)); }
  if (query.trim()) params.set("query", query.trim());
  if (status) params.set("status", status);
  if (roleId) params.set("role_id", roleId);
  if (taskKind) params.set("task_kind", taskKind);
  if (deliverable) params.set("deliverable", deliverable);
  if (dateFrom) params.set("date_from", dateFrom);
  if (dateTo) params.set("date_to", dateTo);
  params.set("timezone", timezone);
  const response = await readFetch(`${API_ORIGIN}/v1/${resultsOnly ? "research-results" : "research-tasks"}?${params}`, {
    cache: "no-store", credentials: API_CREDENTIALS,
  }, signal ? { signal } : {});
  if (!response.ok) throw new ApiError(response.status);
  const raw: unknown = await response.json();
  if (!raw || typeof raw !== "object" || !("items" in raw) || !("next_cursor" in raw) ||
      !Array.isArray(raw.items) || raw.items.length > limit ||
      (raw.next_cursor !== null && (typeof raw.next_cursor !== "string" || !raw.next_cursor || raw.next_cursor.length > 512))) {
    throw new Error("Invalid task catalog");
  }
  const data = raw as Record<string, unknown>;
  for (const row of raw.items) {
    if (!row || typeof row !== "object" || !UUID.test(row.task_id) ||
        typeof row.goal !== "string" || !row.goal.trim() || typeof row.status !== "string" || !STATUSES.has(row.status) ||
        (row.current_run_id !== null && (typeof row.current_run_id !== "string" || !UUID.test(row.current_run_id))) ||
        !date(row.created_at) || !date(row.updated_at) || (row.completed_at !== null && !date(row.completed_at)) ||
        typeof row.report_available !== "boolean" || !TASK_KINDS.has(row.task_kind) ||
        !(row.role_id === null || typeof row.role_id === "string" && UUID.test(row.role_id)) ||
        !nullableString(row.role_title) || !nullableString(row.role_company) ||
        !Array.isArray(row.deliverables) || !row.deliverables.every((item: unknown) =>
          typeof item === "string" && DELIVERABLES.has(item as PreparationDeliverable)) ||
        !(row.generation === null || Number.isSafeInteger(row.generation) && row.generation > 0) ||
        !(row.report_revision === null || Number.isSafeInteger(row.report_revision) && row.report_revision > 0)) {
      throw new Error("Invalid task catalog item");
    }
  }
  const pagination = "page" in data || "page_size" in data || "total" in data || "total_pages" in data;
  if (pagination && (!Number.isSafeInteger(data.page) || (data.page as number) < 1 ||
    data.page_size !== limit || !Number.isSafeInteger(data.total) || (data.total as number) < 0 ||
    !Number.isSafeInteger(data.total_pages) || (data.total_pages as number) < 1 ||
    (page !== undefined && data.page !== page))) throw new Error("Invalid task catalog pagination");
  const { page: currentPage, page_size: pageSize, total, total_pages: totalPages } = data;
  return {
    ...(raw as CatalogPage),
    ...(pagination ? { pagination: {
      page: currentPage as number, page_size: pageSize as number,
      total: total as number, total_pages: totalPages as number,
    } } : {}),
  };
}

// 报告按岗位合并版本；接口分页只描述报告任务，不等于分组后的岗位数。
export function fetchResultCatalog(options: Parameters<typeof fetchTaskCatalog>[0] = {}): Promise<CatalogPage> {
  return fetchTaskCatalog({ ...options, limit: 100, resultsOnly: true });
}

// 同一目标已经有更新的完成报告时，更早的信息补充请求只是历史遗留，不能再占据“下一步”。
// 待确认的草案例外：它带着用户的补充内容等用户做决定，是否执行只能由用户决定，
// 不能因为别的任务完成了就被隐藏。
export function dropSupersededWaiting(waiting: OverviewTask[], results: OverviewTask[]): OverviewTask[] {
  const finishedAt = new Map<string, number>();
  for (const row of results) {
    const key = row.goal.trim();
    const at = Date.parse(row.updated_at);
    if (at > (finishedAt.get(key) ?? Number.NEGATIVE_INFINITY)) finishedAt.set(key, at);
  }
  return waiting.filter((row) => {
    if (row.pending_action === "confirmation") return true;
    const finished = finishedAt.get(row.goal.trim());
    return finished === undefined || finished < Date.parse(row.updated_at);
  });
}

// Results are newest first. Stop as soon as all active roles have a readable report.
export async function latestRoleReports(roles: { id: string }[], signal: AbortSignal): Promise<Map<string, string>> {
  const missing = new Set(roles.map((role) => role.id));
  const reports = new Map<string, string>();
  const seen = new Set<string>();
  let cursor: string | undefined;
  while (missing.size && !signal.aborted) {
    const page = await fetchResultCatalog({ cursor, signal, taskKind: "interview_preparation" });
    for (const item of page.items) {
      if (item.report_available && item.role_id && missing.delete(item.role_id)) {
        reports.set(item.role_id, "/research/" + item.task_id + "/report");
      }
    }
    if (!page.next_cursor) break;
    cursor = page.next_cursor;
    if (seen.has(cursor)) throw new Error("Repeated catalog cursor");
    seen.add(cursor);
  }
  return reports;
}
