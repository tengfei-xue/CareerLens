import { API_CREDENTIALS, API_ORIGIN as ORIGIN } from "./api-credentials.ts";
import { sessionFetch } from "./session-fetch.ts";
const COUNT_KEYS = [
  "profile_versions", "role_versions", "role_progress", "interview_reviews", "preparation_drafts", "saved_resources",
  "role_requirement_decisions", "learning_results", "saved_resource_file_blobs",
  "job_postings", "job_discovery_runs", "active_job_discovery_runs",
  "preferences", "preparation_schedules", "tasks", "task_answers", "runs", "reports", "task_events",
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
  scope_binding: string;
  snapshot_at: string;
  counts: Record<typeof COUNT_KEYS[number], number>;
  blockers: DeletionBlocker[];
  memory_availability: "installed" | "not_installed";
  excluded_data: string[];
};
export type PersonalDeletionReceipt = {
  request_id: string;
  state: "completed";
  requested_at: string;
  completed_at: string;
};

export function deletionObstacles(counts: PersonalDeletionPreview["counts"], scope: "history" | "account"): string[] {
  const messages: string[] = [];
  if (counts.active_tasks) messages.push(`${counts.active_tasks} 个任务尚未结束，请先完成或取消任务。`);
  if (counts.active_model_requests) messages.push(`${counts.active_model_requests} 次模型请求处理中。`);
  if (counts.unresolved_model_usage) messages.push(`${counts.unresolved_model_usage} 笔模型用量待核对，请从用量明细下载凭据交给管理员。`);
  const pending = counts.live_run_leases + counts.live_outbox_claims;
  if (pending) messages.push(`${pending} 项任务执行或投递尚未释放，请稍后重试。`);
  if (scope === "account") {
    if (counts.active_job_discovery_runs) messages.push(`${counts.active_job_discovery_runs} 个岗位搜索仍在进行。`);
    if (counts.linked_source_versions) messages.push(`请联系管理员确认 ${counts.linked_source_versions} 个关联来源的归属。`);
  }
  return messages;
}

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
  const response = await sessionFetch(ORIGIN + "/v1/privacy/deletion/preview", {
    method: "POST", cache: "no-store", credentials: API_CREDENTIALS,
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
      typeof data.scope_binding !== "string" || !/^[a-f0-9]{64}$/.test(data.scope_binding) ||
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
    [(counts.live_run_leases as number) + (counts.live_outbox_claims as number) + (counts.active_job_discovery_runs as number), "background_work_must_finish"],
  ];
  if (needs.some(([count, blocker]) => Boolean(count) !== blockers.includes(blocker)) ||
      (data.memory_availability === "not_installed" && counts.memories !== 0)) throw invalid();
  return data as PersonalDeletionPreview;
}

export async function requestPersonalDeletion(requestId: string, scopeBinding: string, signal?: AbortSignal): Promise<PersonalDeletionReceipt> {
  if (!/^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i.test(requestId) || !/^[a-f0-9]{64}$/.test(scopeBinding)) {
    throw new PersonalDeletionApiError(0, "INVALID_REQUEST_ID");
  }
  const timeout = AbortSignal.timeout(20000);
  const response = await sessionFetch(ORIGIN + "/v1/privacy/deletion", {
    method: "POST", cache: "no-store", credentials: API_CREDENTIALS,
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ request_id: requestId, scope_binding: scopeBinding }),
    signal: signal ? AbortSignal.any([signal, timeout]) : timeout,
  });
  let data: unknown;
  try {
    if (response.headers.get("content-type")?.split(";")[0]?.trim() !== "application/json") throw new Error();
    const body = await response.text();
    if (body.length > 32768) throw new Error();
    data = JSON.parse(body);
  } catch { throw new PersonalDeletionApiError(response.status, "INVALID_RECEIPT"); }
  if (!response.ok) {
    let code = "";
    if (object(data) && object(data.error) && typeof data.error.code === "string" && /^[A-Z_]{1,80}$/.test(data.error.code)) code = data.error.code;
    throw new PersonalDeletionApiError(response.status, code);
  }
  if (!object(data) || data.request_id !== requestId.toLowerCase() || data.state !== "completed" ||
      typeof data.requested_at !== "string" || !Number.isFinite(Date.parse(data.requested_at)) ||
      typeof data.completed_at !== "string" || !Number.isFinite(Date.parse(data.completed_at)) ||
      !/(Z|[+-]\d{2}:\d{2})$/.test(data.requested_at) || !/(Z|[+-]\d{2}:\d{2})$/.test(data.completed_at) ||
      Date.parse(data.completed_at) < Date.parse(data.requested_at)) {
    throw new PersonalDeletionApiError(0, "INVALID_RECEIPT");
  }
  return data as PersonalDeletionReceipt;
}

export function personalDeletionSubmissionErrorMessage(cause: unknown): string {
  if (cause instanceof PersonalDeletionApiError) {
    if (cause.code === "PERSONAL_DELETION_SCOPE_CHANGED") return "当前工作区或用户身份已变化，原删除请求未用于当前身份。请切回原工作区身份后再核对。";
    const blockers: Record<string, string> = {
      TASKS_MUST_STOP: "还有未结束的面试准备。请先结束任务，再使用原请求重试。",
      MODEL_REQUEST_IN_FLIGHT: "模型仍在处理请求。请等待请求结束后使用原请求重试。",
      MODEL_USAGE_REQUIRES_RECONCILIATION: "模型用量尚未确认，暂时不能删除。",
      LINKED_SOURCES_REQUIRE_OWNERSHIP_REVIEW: "背景关联的资料归属尚未核对，暂时不能删除。",
      BACKGROUND_WORK_MUST_FINISH: "后台仍在处理任务，请等待完成后使用原请求重试。",
      LINKED_RECORDS_REQUIRE_OWNERSHIP_REVIEW: "关联记录需要先完成归属核对。",
    };
    if (blockers[cause.code]) return blockers[cause.code];
    if (cause.code === "PERSONAL_DELETION_UNAVAILABLE") return "删除服务暂时不可用。数据未确认删除，请稍后重试。";
    if (cause.code === "PERSONAL_DELETION_BUSY") return "数据正在变更或已有删除请求处理中，请稍后重试。";
    if (cause.status === 429) return "已有删除请求正在处理，请稍后重试。";
    if (cause.status === 403) return "当前工作区访问未获允许，请检查本机身份与访问地址。";
  }
  return "暂时无法确认删除结果。请保留此页面，使用原请求重试核对；确认前不要重新创建删除请求。";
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
