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
