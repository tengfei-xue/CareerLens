const ORIGIN = "http://127.0.0.1:8000";
const COUNT_KEYS = [
  "profile_versions", "role_versions", "preparation_drafts", "saved_resources",
  "preferences", "preparation_schedules", "tasks", "runs", "reports", "task_events",
  "checkpoints", "model_runs", "active_tasks", "active_model_requests",
  "unresolved_model_usage", "linked_source_versions", "research_outbox_events",
  "tool_operations", "model_run_consents", "model_run_evidence_seals",
  "model_report_publications", "checkpoint_blobs", "checkpoint_writes",
  "tool_operation_evidence", "tool_attempts", "approvals", "usage_ledger", "memories",
  "live_run_leases", "live_outbox_claims", "model_budget_accounts",
  "model_run_evidence_seal_items", "claims", "citations",
] as const;
const BLOCKERS = [
  "tasks_must_stop", "model_request_in_flight", "model_usage_requires_reconciliation",
  "linked_sources_require_ownership_review",
  "background_work_must_finish",
] as const;
const EXCLUSIONS = [
  "shared_source_files_and_indexes", "other_members_data",
  "browser_only_records_and_downloaded_exports", "external_provider_records_and_backups",
] as const;
export type DeletionBlocker = typeof BLOCKERS[number];
export type PersonalDeletionPreview = {
  schema_version: "cr-personal-deletion-preview-v1";
  scope: "current_user_in_current_workspace";
  snapshot_at: string;
  counts: Record<typeof COUNT_KEYS[number], number>;
  blockers: DeletionBlocker[];
  memory_availability: "installed" | "not_installed";
  excluded_data: string[];
};

export class PersonalDeletionApiError extends Error {
  readonly status: number;
  readonly code: string;
  constructor(status: number, code = "") {
    super("删除范围查询未完成");
    this.status = status; this.code = code;
  }
}

function object(value: unknown): value is Record<string, unknown> {
  return Boolean(value) && typeof value === "object" && !Array.isArray(value);
}

export async function requestDeletionPreview(signal?: AbortSignal): Promise<PersonalDeletionPreview> {
  const timeout = AbortSignal.timeout(15000);
  const response = await fetch(ORIGIN + "/v1/privacy/deletion/preview", {
    method: "POST", cache: "no-store", credentials: "omit",
    signal: signal ? AbortSignal.any([signal, timeout]) : timeout,
  });
  if (!response.ok) {
    let code = "";
    try {
      const data: unknown = await response.json();
      if (object(data) && object(data.error) && typeof data.error.code === "string" && /^[A-Z_]{1,80}$/.test(data.error.code)) code = data.error.code;
    } catch { /* Fall back to HTTP status; never display raw server text. */ }
    throw new PersonalDeletionApiError(response.status, code);
  }
  const invalid = () => new PersonalDeletionApiError(0, "INVALID_PREVIEW");
  if (response.headers.get("content-type")?.split(";")[0]?.trim() !== "application/json") throw invalid();
  const body = await response.text();
  if (body.length > 32768) throw invalid();
  let data: unknown;
  try { data = JSON.parse(body); } catch { throw invalid(); }
  if (!object(data) || data.schema_version !== "cr-personal-deletion-preview-v1" ||
      data.scope !== "current_user_in_current_workspace" ||
      typeof data.snapshot_at !== "string" || !Number.isFinite(Date.parse(data.snapshot_at)) ||
      !object(data.counts) || !Array.isArray(data.blockers) ||
      !Array.isArray(data.excluded_data) ||
      !["installed", "not_installed"].includes(String(data.memory_availability))) throw invalid();
  const counts = data.counts, blockers = data.blockers, exclusions = data.excluded_data;
  if (COUNT_KEYS.some((key) => !Number.isSafeInteger(counts[key]) || (counts[key] as number) < 0) ||
      blockers.some((value) => !BLOCKERS.includes(value)) ||
      exclusions.length !== EXCLUSIONS.length ||
      EXCLUSIONS.some((key) => !exclusions.includes(key))) throw invalid();
  // Never turn contradictory blocker data into a reassuring empty state.
  const needs: [number, DeletionBlocker][] = [
    [counts.active_tasks as number, "tasks_must_stop"],
    [counts.active_model_requests as number, "model_request_in_flight"],
    [counts.unresolved_model_usage as number, "model_usage_requires_reconciliation"],
    [counts.linked_source_versions as number, "linked_sources_require_ownership_review"],
    [(counts.live_run_leases as number) + (counts.live_outbox_claims as number), "background_work_must_finish"],
  ];
  if (needs.some(([count, blocker]) => Boolean(count) !== blockers.includes(blocker)) ||
      (data.memory_availability === "not_installed" && counts.memories !== 0)) throw invalid();
  return data as PersonalDeletionPreview;
}

export function personalDeletionErrorMessage(cause: unknown): string {
  if (cause instanceof PersonalDeletionApiError) {
    if (cause.code === "INVALID_PREVIEW") return "删除范围信息校验未通过，请重新查询。";
    if (cause.status === 403) return "当前工作区访问未获允许，请检查本机身份与访问地址。";
    if (cause.status === 404) return "当前服务尚未启用删除范围查询，请检查服务版本和工作区配置。";
    if (cause.status === 429) return "已有删除范围查询正在处理，请稍后重试。";
    if (cause.code === "PERSONAL_DELETION_PREVIEW_TIMEOUT") return "查询超时，请稍后重试。未提交删除申请。";
  }
  return "暂时无法查询删除范围，请检查服务连接后重试。未提交删除申请。";
}
