import { ApiError } from "./research-api.ts";

export type CatalogItem = {
  task_id: string; goal: string; status: string; current_run_id: string | null;
  created_at: string; updated_at: string; completed_at: string | null; report_available: boolean;
};
export type CatalogPage = { items: CatalogItem[]; next_cursor: string | null };
const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;
const STATUSES = new Set(["queued", "running", "waiting_user", "paused", "retry_wait", "reconciling", "succeeded", "partial", "failed", "cancelled"]);
function date(value: unknown): value is string { return typeof value === "string" && Number.isFinite(Date.parse(value)); }

export async function fetchTaskCatalog({ resultsOnly = false, cursor, query = "", status = "", signal }: {
  resultsOnly?: boolean; cursor?: string; query?: string; status?: string; signal?: AbortSignal;
} = {}): Promise<CatalogPage> {
  const params = new URLSearchParams({ limit: "20" });
  if (cursor) params.set("cursor", cursor);
  if (query.trim()) params.set("query", query.trim());
  if (status) params.set("status", status);
  const response = await fetch(`http://127.0.0.1:8000/v1/${resultsOnly ? "research-results" : "research-tasks"}?${params}`, {
    cache: "no-store", credentials: "include", signal: signal ? AbortSignal.any([signal, AbortSignal.timeout(8000)]) : AbortSignal.timeout(8000),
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
        typeof row.report_available !== "boolean") throw new Error("Invalid task catalog item");
  }
  return data as CatalogPage;
}
