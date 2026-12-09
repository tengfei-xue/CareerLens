import { API_CREDENTIALS, API_ORIGIN } from "./api-credentials.ts";
import { ApiError } from "./research-api.ts";
import type { PreparationDeliverable } from "./roles-api.ts";

export type CatalogItem = {
  task_id: string; goal: string; status: string; current_run_id: string | null;
  created_at: string; updated_at: string; completed_at: string | null; report_available: boolean;
  task_kind: "interview_preparation" | "profile_report" | "source_research";
  role_id: string | null; role_title: string | null; role_company: string | null;
  deliverables: PreparationDeliverable[]; generation: number | null; report_revision: number | null;
};
export type CatalogPage = { items: CatalogItem[]; next_cursor: string | null };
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

type TaskOverview = { current: OverviewTask | null; waiting: OverviewTask[]; results: OverviewTask[]; blocked: OverviewTask[] };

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
  const response = await fetch(`${API_ORIGIN}/v1/research-tasks/overview`, {
    cache: "no-store", credentials: API_CREDENTIALS,
    signal: AbortSignal.any([signal, AbortSignal.timeout(8000)]),
  });
  if (!response.ok) throw new ApiError(response.status);
  const data = await response.json();
  if (!data || (data.current !== null && !isOverviewTask(data.current)) ||
      !Array.isArray(data.waiting) || data.waiting.length > 8 ||
      !data.waiting.every((row: unknown) => isOverviewTask(row) && row.pending_action !== null) ||
      !Array.isArray(data.results) || data.results.length > 3 ||
      !data.results.every((row: unknown) => isOverviewTask(row) && row.report_available &&
        (row.status === "succeeded" || row.status === "partial")) ||
      !Array.isArray(data.blocked) || data.blocked.length > 5 ||
      !data.blocked.every((row: unknown) => isOverviewTask(row) &&
        (row.status === "reconciling" || row.status === "retry_wait"))) throw new Error("Invalid task overview");
  return data;
}

export async function fetchTaskCatalog({ resultsOnly = false, cursor, query = "", status = "", roleId,
  taskKind, deliverable, dateFrom, dateTo, timezone = "Asia/Shanghai", signal }: {
  resultsOnly?: boolean; cursor?: string; query?: string; status?: string; roleId?: string;
  taskKind?: CatalogItem["task_kind"] | ""; deliverable?: PreparationDeliverable | "";
  dateFrom?: string; dateTo?: string; timezone?: string; signal?: AbortSignal;
} = {}): Promise<CatalogPage> {
  const params = new URLSearchParams({ limit: "20" });
  if (cursor) params.set("cursor", cursor);
  if (query.trim()) params.set("query", query.trim());
  if (status) params.set("status", status);
  if (roleId) params.set("role_id", roleId);
  if (taskKind) params.set("task_kind", taskKind);
  if (deliverable) params.set("deliverable", deliverable);
  if (dateFrom) params.set("date_from", dateFrom);
  if (dateTo) params.set("date_to", dateTo);
  params.set("timezone", timezone);
  const response = await fetch(`${API_ORIGIN}/v1/${resultsOnly ? "research-results" : "research-tasks"}?${params}`, {
    cache: "no-store", credentials: API_CREDENTIALS, signal: signal ? AbortSignal.any([signal, AbortSignal.timeout(8000)]) : AbortSignal.timeout(8000),
  });
  if (!response.ok) throw new ApiError(response.status);
  const data: unknown = await response.json();
  if (!data || typeof data !== "object" || !("items" in data) || !("next_cursor" in data) ||
      !Array.isArray(data.items) || data.items.length > 20 ||
      (data.next_cursor !== null && (typeof data.next_cursor !== "string" || !data.next_cursor || data.next_cursor.length > 512))) {
    throw new Error("Invalid task catalog");
  }
  for (const row of data.items) {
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
  return data as CatalogPage;
}

// 报告按岗位合并版本；一次只取前若干页会让第 101 条以后静默消失。
// 保留明确上限，并在达到上限时告诉页面还有下一页。
export async function fetchResultCatalog({ pages = 5, signal, ...options }: {
  pages?: number;
} & Parameters<typeof fetchTaskCatalog>[0] = {}): Promise<CatalogPage> {
  const items: CatalogItem[] = [];
  let cursor = options.cursor;
  for (let page = 0; page < pages; page += 1) {
    const result = await fetchTaskCatalog({ ...options, cursor, resultsOnly: true, signal });
    items.push(...result.items);
    cursor = result.next_cursor ?? undefined;
    if (!cursor) return { items, next_cursor: null };
  }
  return { items, next_cursor: cursor ?? null };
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
