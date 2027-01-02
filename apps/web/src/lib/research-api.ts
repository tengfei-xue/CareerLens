import { API_CREDENTIALS, API_ORIGIN } from "./api-credentials.ts";
import type { PreparationDeliverable } from "./roles-api";
import { parseTaskInteraction, validateAnswerReceipt, type AnswerCommand, type SubmitAnswers, type TaskAnswer, type TaskInteraction, type TaskQuestion } from "./task-interaction.ts";
import { parseTaskActivity } from "./task-activity.ts";
import { parsePreparationReport, type PreparationReport } from "./preparation-report.ts";
import { parseModelRecovery, parseRecoveryAttempt, parseRecoveryReceipt, type ModelRecoveryAttempt } from "./model-recovery.ts";
import { parseInterviewExpressions, type InterviewExpressions } from "./interview-expressions.ts";
import { modelRoute, type ModelRoute } from "./model-providers.ts";
import { readFetch } from "./read-retry.ts";
import { sessionFetch } from "./session-fetch.ts";


export class ApiError extends Error {
  readonly status: number;
  readonly code: string | null;

  constructor(status: number, code: string | null = null) {
    super(`Research API returned ${status}`);
    this.status = status;
    this.code = code;
  }
}

export type ResearchStatus = {
  delivery_recovery: { status: "none" | "scheduled" | "waiting" | "exhausted"; attempts: number; limit: number; last_attempt_at: string | null } | null;
  id: string;
  goal: string;
  status: string;
  current_run_id: string | null;
  version: number;
  cancel_requested: boolean;
  pause_requested: boolean;
  generation: number | null;
  parent_run_id?: string | null;
  retry_available?: boolean;
  run_status: string | null;
  error_code: string | null;
  is_terminal?: boolean;
  requires_user_action?: boolean;
  available_actions?: string[];
  poll_after_ms?: number | null;
};

export type RequestIdentity = { taskId: string; goal: string; sourceUrls: string[] };
const TASK_STATUSES = new Set(["waiting_user", "queued", "running", "retry_wait", "reconciling", "paused", "succeeded", "partial", "failed", "cancelled"]);

export function resolveRequestIdentity(
  previous: RequestIdentity | null,
  goal: string,
  sourceUrls: string[],
  createId: () => string = () => crypto.randomUUID(),
  intent: "retry" | "new" = "retry",
): RequestIdentity {
  if (intent === "retry" && previous?.goal === goal &&
      JSON.stringify(previous.sourceUrls) === JSON.stringify(sourceUrls)) return previous;
  return { taskId: createId(), goal, sourceUrls: [...sourceUrls] };
}

type CreatedTask = { task_id: string; run_id: string; generation: number };
type Claim = { id: string; type: string; review_status: string; text: string; citation_ids: string[] };
export const REPORT_SCHEMA_VERSION = "research-report-v1";
const REPORT_TIMEOUT_MS = 15000;

export type ReportPublication = {
  operation_id: string;
  result_sha256: string;
  readback_sha256: string;
};

export type ResearchReport = {
  role_id?: string;
  task?: { task_id: string; status: string; updated_at: string; completed_at: string | null; role_title: string | null; role_company: string | null } | null;
  revisions?: Array<{ revision: number; run_id: string; created_at: string; published: boolean }>;
  overview?: { verdict: string; summary: string; strengths: string[]; risks: string[] } | null;
  body_json: { schema_version: typeof REPORT_SCHEMA_VERSION; adapter: string; goal: string; claims: Claim[]; unknowns: string[]; preparation?: PreparationReport };
  interview_expressions?: InterviewExpressions;
  publication?: ReportPublication;
  citations: Array<{
    claim_id: string;
    ordinal: number;
    source_id: string;
    source_version_id: string;
    chunk_id: string;
    quote: string;
    locator_json: Record<string, unknown>;
  }>;
};

async function request(path: string, init?: RequestInit): Promise<unknown> {
  const { signal: callerSignal, ...rest } = init ?? {};
  const response = await readFetch(`${API_ORIGIN}${path}`, {
    credentials: API_CREDENTIALS,
    ...rest,
    cache: "no-store",
    ...(callerSignal ? { signal: callerSignal } : {}),
  }, {
    timeoutMs: rest.method === "POST" ? 6000 : 8000,
  });
  if (!response.ok) {
    let code: string | null = null;
    try {
      const body = await response.json();
      if (typeof body?.error?.code === "string" && /^[A-Z_]{1,80}$/.test(body.error.code)) code = body.error.code;
    } catch { /* Keep HTTP status for non-JSON errors. */ }
    throw new ApiError(response.status, code);
  }
  return response.status === 204 ? null : response.json();
}

export async function controlResearchTask(taskId: string, action: "pause" | "cancel", expectedVersion: number): Promise<void> {
  if (!Number.isInteger(expectedVersion) || expectedVersion < 1 || expectedVersion > 2147483647 ||
      !["pause", "cancel"].includes(action)) throw new Error("Invalid task control");
  await request(`/v1/research-tasks/${encodeURIComponent(taskId)}/control`, {
    method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ action, expected_version: expectedVersion }),
  });
}

export async function resumeResearchTask(taskId: string, expectedVersion: number): Promise<void> {
  if (!Number.isInteger(expectedVersion) || expectedVersion < 1 || expectedVersion > 2147483647)
    throw new Error("Invalid task version");
  await request(`/v1/research-tasks/${encodeURIComponent(taskId)}/resume`, {
    method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ expected_version: expectedVersion }),
  });
}

export async function closeResearchTask(taskId: string, expectedVersion: number): Promise<void> {
  if (!Number.isInteger(expectedVersion) || expectedVersion < 1 || expectedVersion > 2147483647)
    throw new Error("Invalid task version");
  await request(`/v1/research-tasks/${encodeURIComponent(taskId)}/close`, {
    method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ expected_version: expectedVersion }),
  });
}

export type TaskRetryReceipt = { task_id: string; run_id: string; generation: number; version: number };

export async function retryFailedTask(
  taskId: string,
  expectedVersion: number,
  expectedRunId: string,
  requestId: string,
): Promise<TaskRetryReceipt> {
  const uuid = /^[0-9a-f]{8}-[0-9a-f]{4}-[1-8][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/i;
  if (!Number.isInteger(expectedVersion) || expectedVersion < 1 || expectedVersion > 2147483647 ||
      !uuid.test(expectedRunId) || !uuid.test(requestId)) throw new Error("Invalid task retry");
  const data = record(await request(`/v1/research-tasks/${encodeURIComponent(taskId)}/retry`, {
    method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ expected_version: expectedVersion, expected_run_id: expectedRunId, request_id: requestId }),
  }));
  if (data.task_id !== taskId || !string(data.run_id) || !uuid.test(data.run_id) ||
      !Number.isSafeInteger(data.generation) || (data.generation as number) < 2 ||
      !Number.isSafeInteger(data.version) || (data.version as number) < 2) throw new Error("Invalid retry receipt");
  return { task_id: taskId, run_id: data.run_id, generation: data.generation as number, version: data.version as number };
}

export async function fetchModelRecovery(taskId: string) {
  return parseModelRecovery(await request(`/v1/research-tasks/${encodeURIComponent(taskId)}/model-publish-recovery`), taskId);
}

export async function removeFailedTask(taskId: string, expectedVersion: number): Promise<void> {
  if (!Number.isInteger(expectedVersion) || expectedVersion < 1 || expectedVersion > 2147483647) {
    throw new Error("Invalid task removal");
  }
  await request(`/v1/research-tasks/${encodeURIComponent(taskId)}/remove`, {
    method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ expected_version: expectedVersion }),
  });
}

export async function fetchTaskInteraction(taskId: string) {
  return parseTaskInteraction(await request(`/v1/research-tasks/${encodeURIComponent(taskId)}/interaction`), taskId);
}
export async function saveTaskAnswerDraft(taskId: string, command: AnswerCommand) {
  return parseTaskInteraction(await request(`/v1/research-tasks/${encodeURIComponent(taskId)}/interaction/draft`, {
    method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify(command),
  }), taskId);
}
export async function submitTaskAnswers(taskId: string, command: SubmitAnswers) {
  return validateAnswerReceipt(await request(`/v1/research-tasks/${encodeURIComponent(taskId)}/interaction/submit`, {
    method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(command),
  }), taskId, command);
}

export async function recoverModelPublication(attempt: ModelRecoveryAttempt) {
  const valid = parseRecoveryAttempt(attempt, attempt.taskId);
  return parseRecoveryReceipt(await request(`/v1/research-tasks/${encodeURIComponent(valid.taskId)}/model-publish-recovery`, {
    method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ run_id: valid.runId, request_id: valid.requestId, expected_resume_no: valid.resumeNo }),
  }), valid);
}

function record(value: unknown): Record<string, unknown> {
  if (typeof value !== "object" || value === null || Array.isArray(value)) throw new Error("Invalid response");
  return value as Record<string, unknown>;
}

function string(value: unknown): value is string { return typeof value === "string"; }

function deliveryRecovery(value: unknown): ResearchStatus["delivery_recovery"] | undefined {
  if (value === null) return null;
  if (typeof value !== "object" || Array.isArray(value)) return undefined;
  const data = value as Record<string, unknown>;
  if (!["none", "scheduled", "waiting", "exhausted"].includes(String(data.status)) ||
      !Number.isSafeInteger(data.attempts) || (data.attempts as number) < 0 ||
      !Number.isSafeInteger(data.limit) || (data.limit as number) < 1 ||
      !(data.last_attempt_at === null || string(data.last_attempt_at))) return undefined;
  return { status: data.status as NonNullable<ResearchStatus["delivery_recovery"]>["status"],
    attempts: data.attempts as number, limit: data.limit as number, last_attempt_at: data.last_attempt_at as string | null };
}

export async function createResearchTask(taskId: string, goal: string, sourceUrls: string[]): Promise<CreatedTask> {
  const data = record(await request("/v1/research-tasks", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ task_id: taskId, goal, source_urls: sourceUrls }),
  }));
  if (!string(data.task_id) || !string(data.run_id) || typeof data.generation !== "number") throw new Error("Invalid response");
  return { task_id: data.task_id, run_id: data.run_id, generation: data.generation };
}

export async function fetchResearchStatus(taskId: string, signal?: AbortSignal): Promise<ResearchStatus> {
  const data = record(await request(`/v1/research-tasks/${encodeURIComponent(taskId)}`, { signal }));
  const recovery = deliveryRecovery(data.delivery_recovery);
  if (data.id !== taskId || !string(data.goal) || !string(data.status) || !TASK_STATUSES.has(data.status) ||
      !(data.current_run_id === null || string(data.current_run_id)) ||
      !(data.parent_run_id === undefined || data.parent_run_id === null || string(data.parent_run_id)) ||
      !(data.retry_available === undefined || typeof data.retry_available === "boolean") ||
      typeof data.cancel_requested !== "boolean" || typeof data.pause_requested !== "boolean" ||
      !(data.run_status === null || (string(data.run_status) && TASK_STATUSES.has(data.run_status))) ||
      !(data.error_code === null || string(data.error_code)) ||
      !(data.is_terminal === undefined || typeof data.is_terminal === "boolean") ||
      !(data.requires_user_action === undefined || typeof data.requires_user_action === "boolean") ||
      !(data.available_actions === undefined || Array.isArray(data.available_actions) && data.available_actions.every(string)) ||
      !(data.poll_after_ms === undefined || data.poll_after_ms === null ||
        Number.isSafeInteger(data.poll_after_ms) && (data.poll_after_ms as number) >= 0) ||
      recovery === undefined) {
    throw new Error("Invalid response");
  }
  return {
    id: data.id,
    goal: data.goal,
    status: data.status,
    current_run_id: string(data.current_run_id) ? data.current_run_id : null,
    version: safeInteger(data.version, 1),
    cancel_requested: data.cancel_requested === true,
    pause_requested: data.pause_requested === true,
    generation: data.generation === null ? null : safeInteger(data.generation, 1),
    parent_run_id: string(data.parent_run_id) ? data.parent_run_id : null,
    retry_available: data.retry_available === true,
    run_status: string(data.run_status) ? data.run_status : null,
    error_code: string(data.error_code) ? data.error_code : null,
    delivery_recovery: recovery,
    ...(data.is_terminal === undefined ? {} : { is_terminal: data.is_terminal }),
    ...(data.requires_user_action === undefined ? {} : { requires_user_action: data.requires_user_action }),
    ...(data.available_actions === undefined ? {} : { available_actions: data.available_actions as string[] }),
    ...(data.poll_after_ms === undefined ? {} : { poll_after_ms: data.poll_after_ms as number | null }),
  };
}

export async function fetchTaskActivity(taskId: string, before?: number, signal?: AbortSignal) {
  if (before !== undefined && (!Number.isSafeInteger(before) || before < 1)) throw new Error("Invalid activity cursor");
  const query = before === undefined ? "" : `&before=${before}`;
  return parseTaskActivity(await request(`/v1/research-tasks/${encodeURIComponent(taskId)}/activity?limit=30${query}`, { signal }), taskId, before);
}

export type CitationSourceGroup = {
  file: string;
  saved?: boolean;
  source_id: string;
  source_version_id: string;
  locator_json: Record<string, unknown>;
  citation_count: number;
  tasks: Array<{ task_id: string; goal: string }>;
};

export type CitationSourceSummary = {
  items: CitationSourceGroup[];
  reports_scanned: number;
  reports_unreadable: number;
  truncated: boolean;
};

export function parseCitationSources(value: unknown): CitationSourceSummary {
  const data = record(value);
  if (!Array.isArray(data.items) || typeof data.truncated !== "boolean") throw new Error("Invalid response");
  const items = data.items.map((raw): CitationSourceGroup => {
    const item = record(raw);
    if ((item.saved !== undefined && typeof item.saved !== "boolean") ||
        !string(item.file) || !item.file || !string(item.source_id) || !string(item.source_version_id) ||
        !Array.isArray(item.tasks)) throw new Error("Invalid response");
    const tasks = item.tasks.map((rawTask) => {
      const task = record(rawTask);
      if (!string(task.task_id) || !string(task.goal)) throw new Error("Invalid response");
      return { task_id: task.task_id, goal: task.goal };
    });
    return { file: item.file, ...(item.saved !== undefined ? { saved: item.saved } : {}), source_id: item.source_id, source_version_id: item.source_version_id,
      locator_json: record(item.locator_json), citation_count: safeInteger(item.citation_count, 1), tasks };
  });
  return { items, reports_scanned: safeInteger(data.reports_scanned, 0),
    reports_unreadable: safeInteger(data.reports_unreadable, 0), truncated: data.truncated };
}

export async function fetchCitationSources(roleId: string, signal?: AbortSignal): Promise<CitationSourceSummary> {
  const query = roleId ? `?role_id=${encodeURIComponent(roleId)}` : "";
  const timeout = AbortSignal.timeout(REPORT_TIMEOUT_MS);
  return parseCitationSources(await request(`/v1/research-results/citation-sources${query}`,
    { signal: signal ? AbortSignal.any([signal, timeout]) : timeout }));
}

export async function fetchResearchReport(taskId: string, signal?: AbortSignal): Promise<ResearchReport> {
  const data = record(await request(`/v1/research-tasks/${encodeURIComponent(taskId)}/report`,
    signal ? { signal: AbortSignal.any([signal, AbortSignal.timeout(REPORT_TIMEOUT_MS)]) } : undefined));
  const body = record(data.body_json);
  if (body.schema_version !== REPORT_SCHEMA_VERSION || !string(body.adapter) || !string(body.goal) ||
      !Array.isArray(body.claims) || !Array.isArray(body.unknowns) || !Array.isArray(data.citations)) {
    throw new Error("Invalid response");
  }
  const claims = body.claims.map((raw): Claim => {
    const claim = record(raw);
    if (!string(claim.id) || !string(claim.type) || !string(claim.review_status) || !string(claim.text) ||
        !Array.isArray(claim.citation_ids) || !claim.citation_ids.every(string)) throw new Error("Invalid response");
    return { id: claim.id, type: claim.type, review_status: claim.review_status, text: claim.text, citation_ids: claim.citation_ids };
  });
  const citations = data.citations.map((raw) => {
    const citation = record(raw);
    if (!string(citation.claim_id) || !string(citation.source_id) || !string(citation.source_version_id) ||
        !string(citation.chunk_id) || !string(citation.quote)) throw new Error("Invalid response");
    return { claim_id: citation.claim_id, ordinal: safeInteger(citation.ordinal, 0), source_id: citation.source_id, source_version_id: citation.source_version_id,
      chunk_id: citation.chunk_id, quote: citation.quote, locator_json: record(citation.locator_json) };
  });
  if (!body.unknowns.every(string)) throw new Error("Invalid response");
  const publicationKeys = ["operation_id", "result_sha256", "readback_sha256"] as const;
  const presentPublicationKeys = publicationKeys.filter((key) => key in data);
  let publication: ReportPublication | undefined;
  if (presentPublicationKeys.length > 0) {
    if (presentPublicationKeys.length !== publicationKeys.length ||
        !string(data.operation_id) ||
        !/^[0-9a-f]{8}-[0-9a-f]{4}-[1-8][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/.test(data.operation_id) ||
        !string(data.result_sha256) || !/^[0-9a-f]{64}$/.test(data.result_sha256) ||
        !string(data.readback_sha256) || !/^[0-9a-f]{64}$/.test(data.readback_sha256)) {
      throw new Error("Invalid response");
    }
    publication = {
      operation_id: data.operation_id,
      result_sha256: data.result_sha256,
      readback_sha256: data.readback_sha256,
    };
  }
  const verifiedChunks = new Set(citations.filter((citation) => claims.some((claim) =>
    claim.id === citation.claim_id && claim.type === "fact" && claim.review_status === "verified" &&
    claim.citation_ids.includes(citation.chunk_id))).map((citation) => citation.chunk_id));
  const preparation = body.preparation === undefined ? undefined : parsePreparationReport(body.preparation, verifiedChunks);
  const checklist = preparation?.sections.find((section) => section.kind === "interview_checklist");
  const interviewExpressions = !checklist || data.interview_expressions == null
    ? undefined
    : parseInterviewExpressions(
      data.interview_expressions,
      checklist.items.map((item) => ({
        line: item.requirement_line,
        text: item.requirement,
      })),
    );
  if (preparation && (preparation.method === "model-requirement-actions-v1"
    ? !["deepseek-strict-preparation-report-v3", "deepseek-strict-preparation-report-v4", "deepseek-strict-preparation-report-v5"].includes(body.adapter) || !publication
    : body.adapter !== "deterministic-copy-v1" || publication)) throw new Error("Invalid preparation adapter");
  const roleId = preparation && string(data.role_id) && UUID.test(data.role_id) ? data.role_id : undefined;
  let task: ResearchReport["task"] = null;
  if (data.task !== undefined && data.task !== null) {
    const value = record(data.task);
    if (value.task_id !== taskId || !string(value.status) || !TASK_STATUSES.has(value.status) || !string(value.updated_at) || !Number.isFinite(Date.parse(value.updated_at)) || !(value.completed_at === null || string(value.completed_at) && Number.isFinite(Date.parse(value.completed_at))) || !(value.role_title === null || string(value.role_title)) || !(value.role_company === null || string(value.role_company))) throw new Error("Invalid response");
    task = value as ResearchReport["task"];
  }
  const revisions: ResearchReport["revisions"] = [];
  if (data.revisions !== undefined) {
    if (!Array.isArray(data.revisions)) throw new Error("Invalid response");
    for (const raw of data.revisions) {
      const value = record(raw);
      if (!Number.isInteger(value.revision) || (value.revision as number) < 1 || !string(value.run_id) || !UUID.test(value.run_id) || !string(value.created_at) || !Number.isFinite(Date.parse(value.created_at)) || typeof value.published !== "boolean") throw new Error("Invalid response");
      revisions.push({ revision: value.revision as number, run_id: value.run_id, created_at: value.created_at, published: value.published });
    }
  }
  let overview: ResearchReport["overview"] = null;
  if (data.overview !== undefined && data.overview !== null) {
    const value = record(data.overview);
    if (!string(value.verdict) || !string(value.summary) || !Array.isArray(value.strengths) || !value.strengths.every(string) || !Array.isArray(value.risks) || !value.risks.every(string)) throw new Error("Invalid response");
    overview = value as ResearchReport["overview"];
  }
  return { task, revisions, overview, ...(roleId ? { role_id: roleId } : {}), ...(interviewExpressions ? { interview_expressions: interviewExpressions } : {}), body_json: { schema_version: REPORT_SCHEMA_VERSION, adapter: body.adapter, goal: body.goal,
    claims, unknowns: body.unknowns, ...(preparation ? { preparation } : {}) }, ...(publication ? { publication } : {}), citations };
}

export async function fetchCitationSource(
  taskId: string,
  chunkId: string,
  signal?: AbortSignal,
): Promise<{ text: string }> {
  const uuid = /^[0-9a-f]{8}-[0-9a-f]{4}-[1-8][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/i;
  if (!uuid.test(taskId) || !uuid.test(chunkId)) throw new Error("Invalid citation source");
  const response = await sessionFetch(
    `${API_ORIGIN}/v1/research-tasks/${encodeURIComponent(taskId)}/citations/${encodeURIComponent(chunkId)}/source`,
    {
      cache: "no-store",
      credentials: API_CREDENTIALS,
      signal: signal ? AbortSignal.any([signal, AbortSignal.timeout(8000)]) : AbortSignal.timeout(8000),
    },
  );
  if (!response.ok) throw new ApiError(response.status, null);
  return { text: await response.text() };
}

export type ModelPlanLookupStatus = "pending_confirmation" | "confirmed" | "rejected";

export type ModelPlanConsent = {
  consent_version: "model-consent-v1";
  purpose: "bounded_job_report";
  data_categories: readonly string[];
  processing: ModelRoute & {
    graph_version: "research-model-v2";
    payload_version: "profile-report-payload-v2" | "preparation-report-payload-v3" | "preparation-report-payload-v4" | "preparation-report-payload-v5";
    adapter_version: "deepseek-strict-profile-report-v2" | "deepseek-strict-preparation-report-v3" | "deepseek-strict-preparation-report-v4" | "deepseek-strict-preparation-report-v5";
    report_schema: "research-report-v1";
  };
  limits: {
    request_limit: number;
    input_ceiling: number;
    output_ceiling: number;
    payload_bytes: number;
    response_bytes: number;
    network_deadline_seconds: number;
  };
  pricing: {
    pricing_version: string;
    pricing_sha256: string;
    currency: "CNY";
    input_micro_per_million: number;
    output_micro_per_million: number;
    fixed_micro: number;
    rounding_rule: "ceil_total_v1";
    upper_bound_evidence_sha256: string;
    billing_output_ceiling: number;
  };
  authorization: {
    account_id: string;
    authorization_version: string;
    authorization_digest: string;
  };
  quota: {
    request_limit: number;
    input_token_limit: number;
    output_token_limit: number;
    cost_limit_micro: number;
  };
  valid_from: string;
  expires_at: string;
  config_digest: string;
};
export type ModelPlanRevision = {
  revision: number;
  status: ModelPlanLookupStatus;
  content: PlanContent;
  model_consent: ModelPlanConsent;
};
export type PreparationAnswerBatch = {
  batch_no: number;
  round_id: string;
  questions_digest: string;
  answers_digest: string;
  questions: TaskQuestion[];
  answers: TaskAnswer[];
};
export type ModelPlan = {
  byok_target?: { provider: string; model: string; host: string } | null;
  task_id: string;
  run_id: string;
  generation: number;
  task_status: string;
  run_status: string;
  revision: number;
  plan_status: ModelPlanLookupStatus;
  snapshot: {
    schema_version: "profile-plan-v2";
    request: ProfileInput;
    plan: ModelPlanRevision;
    preparation?: PreparationBinding;
    answer_round?: Pick<NonNullable<TaskInteraction["interaction"]>, "questions" | "answers">;
    answer_batches?: PreparationAnswerBatch[];
  };
  source_coverage?: { total: number; covered: number; uncovered_lines: number[] } | null;
  digest: string;
  history: Array<{
    seq: number;
    event_type: string;
    payload: { plan_revision: number; plan_digest: string; status: ModelPlanLookupStatus };
    created_at: string;
  }>;
};

const MODEL_PLAN_CATEGORIES = ["profile_facts", "job_description", "research_questions", "sealed_source_evidence"] as const;
const SHA256 = /^[0-9a-f]{64}$/;
const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[1-8][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/i;
const TIMESTAMP = /^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]{1,6})?Z$/;

function safeInteger(value: unknown, min: number, max = Number.MAX_SAFE_INTEGER): number {
  if (typeof value !== "number" || !Number.isSafeInteger(value) || value < min || value > max) throw new Error("Invalid response");
  return value;
}
function sha256(value: unknown): string {
  if (!string(value) || !SHA256.test(value)) throw new Error("Invalid response");
  return value;
}
function timestamp(value: unknown): string {
  if (!string(value) || !TIMESTAMP.test(value) || !Number.isFinite(Date.parse(value))) throw new Error("Invalid response");
  return value;
}
function answerBinding(value: unknown, batchNo?: number): Pick<PreparationAnswerBatch, "questions" | "answers"> {
  const binding = record(value);
  const parsed = parseTaskInteraction({
    task_id: "00000000-0000-4000-8000-000000000001",
    run_id: "00000000-0000-4000-8000-000000000002",
    task_version: 1,
    available: true,
    interaction: {
      revision: 1,
      questions_digest: binding.questions_digest,
      questions: binding.questions,
      answers: binding.answers,
      submitted_at: null,
    },
  }, "00000000-0000-4000-8000-000000000001").interaction!;
  if (parsed.answers.length !== parsed.questions.length ||
      parsed.questions.some((question, index) => question.id !== parsed.answers[index]?.question_id) ||
      new Set(parsed.questions.map((question) => question.requirement_line)).size !== parsed.questions.length) {
    throw new Error("Invalid answer binding");
  }
  if (batchNo !== undefined && parsed.questions.some((question) =>
    question.reason !== (batchNo === 1 ? "background_not_mentioned" : "background_follow_up"))) {
    throw new Error("Invalid answer binding");
  }
  return { questions: parsed.questions, answers: parsed.answers };
}
function modelPlanStatus(value: unknown): ModelPlanLookupStatus {
  if (value !== "pending_confirmation" && value !== "confirmed" && value !== "rejected") throw new Error("Invalid response");
  return value;
}
function modelPlan(value: unknown): ModelPlan {
  const d = record(value);
  const snapshot = record(d.snapshot);
  const plan = record(snapshot.plan);
  const consent = record(plan.model_consent);
  const processing = record(consent.processing);
  const limits = record(consent.limits);
  const pricing = record(consent.pricing);
  const authorization = record(consent.authorization);
  const quota = record(consent.quota);
  if (!string(d.task_id) || !UUID.test(d.task_id) || !string(d.run_id) || !UUID.test(d.run_id) ||
      !string(d.task_status) || !TASK_STATUSES.has(d.task_status) || !string(d.run_status) ||
      !TASK_STATUSES.has(d.run_status) || snapshot.schema_version !== "profile-plan-v2" ||
      d.revision !== plan.revision || d.plan_status !== plan.status || (d.history !== undefined && !Array.isArray(d.history))) {
    throw new Error("Invalid response");
  }
  const revision = safeInteger(d.revision, 1, 20);
  const planStatus = modelPlanStatus(d.plan_status);
  const route = modelRoute(processing.provider, processing.model, processing.endpoint_id);
  if (!route) throw new Error("Invalid response");
  if (certificateString(consent.consent_version) !== "model-consent-v1" ||
      certificateString(consent.purpose) !== "bounded_job_report" ||
      !Array.isArray(consent.data_categories) || consent.data_categories.length !== MODEL_PLAN_CATEGORIES.length ||
      !consent.data_categories.every((value, index) => value === MODEL_PLAN_CATEGORIES[index]) ||
      processing.graph_version !== "research-model-v2" ||
      !([["profile-report-payload-v2", "deepseek-strict-profile-report-v2"],
        ["preparation-report-payload-v3", "deepseek-strict-preparation-report-v3"],
        ["preparation-report-payload-v4", "deepseek-strict-preparation-report-v4"],
        ["preparation-report-payload-v5", "deepseek-strict-preparation-report-v5"]] as unknown[][])
        .some(([payload, adapter]) => processing.payload_version === payload && processing.adapter_version === adapter) ||
      processing.report_schema !== "research-report-v1" || pricing.currency !== "CNY" ||
      pricing.rounding_rule !== "ceil_total_v1") {
    throw new Error("Invalid response");
  }
  const parsedLimits = {
    request_limit: safeInteger(limits.request_limit, 1),
    input_ceiling: safeInteger(limits.input_ceiling, 1),
    output_ceiling: safeInteger(limits.output_ceiling, 1, 65536),
    payload_bytes: safeInteger(limits.payload_bytes, 1024, 131072),
    response_bytes: safeInteger(limits.response_bytes, 1024, 262144),
    network_deadline_seconds: safeInteger(limits.network_deadline_seconds, 1, 600),
  };
  const parsedPricing = {
    pricing_version: certificateString(pricing.pricing_version),
    pricing_sha256: sha256(pricing.pricing_sha256),
    currency: "CNY" as const,
    input_micro_per_million: safeInteger(pricing.input_micro_per_million, 1),
    output_micro_per_million: safeInteger(pricing.output_micro_per_million, 1),
    fixed_micro: safeInteger(pricing.fixed_micro, 0),
    rounding_rule: "ceil_total_v1" as const,
    upper_bound_evidence_sha256: sha256(pricing.upper_bound_evidence_sha256),
    billing_output_ceiling: safeInteger(pricing.billing_output_ceiling, 1, 65536),
  };
  const parsedQuota = {
    request_limit: safeInteger(quota.request_limit, 1),
    input_token_limit: safeInteger(quota.input_token_limit, 1),
    output_token_limit: safeInteger(quota.output_token_limit, 1),
    cost_limit_micro: safeInteger(quota.cost_limit_micro, 1),
  };
  const validFrom = timestamp(consent.valid_from);
  const expiresAt = timestamp(consent.expires_at);
  if (Date.parse(validFrom) >= Date.parse(expiresAt) ||
      parsedQuota.input_token_limit < parsedLimits.input_ceiling ||
      parsedQuota.output_token_limit < parsedLimits.output_ceiling ||
      parsedLimits.output_ceiling > parsedPricing.billing_output_ceiling) {
    throw new Error("Invalid response");
  }
  const payloadVersion = processing.payload_version as ModelPlanConsent["processing"]["payload_version"];
  const adapterVersion = processing.adapter_version as ModelPlanConsent["processing"]["adapter_version"];
  const parsedConsent: ModelPlanConsent = {
    consent_version: "model-consent-v1",
    purpose: "bounded_job_report",
    data_categories: [...MODEL_PLAN_CATEGORIES],
    processing: {
      ...route,
      graph_version: "research-model-v2",
      payload_version: payloadVersion,
      adapter_version: adapterVersion,
      report_schema: "research-report-v1",
    },
    limits: parsedLimits,
    pricing: parsedPricing,
    authorization: {
      account_id: certificateString(authorization.account_id),
      authorization_version: certificateString(authorization.authorization_version),
      authorization_digest: sha256(authorization.authorization_digest),
    },
    quota: parsedQuota,
    valid_from: validFrom,
    expires_at: expiresAt,
    config_digest: sha256(consent.config_digest),
  };
  if (!UUID.test(parsedConsent.authorization.account_id)) throw new Error("Invalid response");
  const content = planContent(plan.content);
  const parsedPlan: ModelPlanRevision = { revision, status: planStatus, content, model_consent: parsedConsent };
  const request = profileInput(snapshot.request);
  const preparation = snapshot.preparation === undefined ? undefined : preparationBinding(snapshot.preparation, request, content);
  if (adapterVersion !== "deepseek-strict-profile-report-v2" && !preparation) throw new Error("Invalid response");
  let answer_round: ModelPlan["snapshot"]["answer_round"];
  if (snapshot.answer_round !== undefined) {
    if (adapterVersion !== "deepseek-strict-preparation-report-v4" || snapshot.answer_batches !== undefined) {
      throw new Error("Invalid answer round");
    }
    const round = record(snapshot.answer_round);
    if (round.schema_version !== "preparation-answer-round-v1" || !string(round.round_id) ||
        !UUID.test(round.round_id)) throw new Error("Invalid answer round");
    sha256(round.answers_digest);
    answer_round = answerBinding(round);
  }
  let answer_batches: ModelPlan["snapshot"]["answer_batches"];
  if (snapshot.answer_batches !== undefined) {
    if (adapterVersion !== "deepseek-strict-preparation-report-v5" || snapshot.answer_round !== undefined ||
        !Array.isArray(snapshot.answer_batches) || snapshot.answer_batches.length < 1 ||
        snapshot.answer_batches.length > 3) throw new Error("Invalid answer batches");
    const roundIds = new Set<string>();
    let previousLines = new Set<number>();
    answer_batches = snapshot.answer_batches.map((raw, index): PreparationAnswerBatch => {
      const batch = record(raw);
      const batchNo = index + 1;
      if (batch.schema_version !== "preparation-answer-batch-v1" || batch.batch_no !== batchNo ||
          !string(batch.round_id) || !UUID.test(batch.round_id) || roundIds.has(batch.round_id)) {
        throw new Error("Invalid answer batch");
      }
      roundIds.add(batch.round_id);
      const binding = answerBinding(batch, batchNo);
      const lines = new Set(binding.questions.map((question) => question.requirement_line));
      if (batchNo > 1 && [...lines].some((line) => !previousLines.has(line))) {
        throw new Error("Invalid answer batch sequence");
      }
      previousLines = lines;
      return {
        batch_no: batchNo,
        round_id: batch.round_id,
        questions_digest: sha256(batch.questions_digest),
        answers_digest: sha256(batch.answers_digest),
        questions: binding.questions,
        answers: binding.answers,
      };
    });
  }
  const history = (d.history ?? []).map((raw: unknown) => {
    const event = record(raw);
    const payload = record(event.payload);
    if (!string(event.event_type) || !event.event_type.startsWith("plan_") || !string(event.created_at)) {
      throw new Error("Invalid response");
    }
    return {
      seq: safeInteger(event.seq, 1),
      event_type: event.event_type,
      payload: {
        plan_revision: safeInteger(payload.plan_revision, 1, 20),
        plan_digest: sha256(payload.plan_digest),
        status: modelPlanStatus(payload.status),
      },
      created_at: event.created_at,
    };
  });
  let destination: ModelPlan["byok_target"] = null;
  if (route.provider === "custom" && d.byok_target != null) {
    const target = record(d.byok_target);
    if (!string(target.host) || !/^[a-zA-Z0-9.:-]+$/.test(target.host) ||
        !string(target.model) || !target.model.trim() || !string(target.provider) || !target.provider.trim()) {
      throw new Error("Invalid model destination");
    }
    destination = { provider: target.provider, host: target.host, model: target.model };
  }
  let sourceCoverage: ModelPlan["source_coverage"];
  if (d.source_coverage !== undefined && d.source_coverage !== null) {
    const coverage = record(d.source_coverage);
    if (!Array.isArray(coverage.uncovered_lines)) throw new Error("Invalid source coverage");
    const uncovered = coverage.uncovered_lines.map((value) => safeInteger(value, 1));
    const total = safeInteger(coverage.total, 1);
    const covered = safeInteger(coverage.covered, 0);
    if (covered + uncovered.length !== total || new Set(uncovered).size !== uncovered.length) {
      throw new Error("Invalid source coverage");
    }
    sourceCoverage = { total, covered, uncovered_lines: uncovered };
  }
  return {
    task_id: d.task_id,
    run_id: d.run_id,
    generation: safeInteger(d.generation, 1),
    task_status: d.task_status,
    run_status: d.run_status,
    revision,
    plan_status: planStatus,
    snapshot: { schema_version: "profile-plan-v2", request, plan: parsedPlan, ...(preparation ? { preparation } : {}),
      ...(answer_round ? { answer_round } : {}), ...(answer_batches ? { answer_batches } : {}) },
    source_coverage: sourceCoverage ?? null,
    ...(route.provider === "custom" ? { byok_target: destination } : {}),
    digest: sha256(d.digest),
    history,
  };
}
function certificateString(value: unknown): string {
  if (!string(value) || !value.trim() || value.length > 128 || value.includes("\0")) throw new Error("Invalid response");
  return value;
}

export async function fetchModelPlan(taskId: string): Promise<ModelPlan> {
  return modelPlan(await request(`/v1/research-tasks/${encodeURIComponent(taskId)}/model-plan`));
}

export async function decideModelPlan(taskId: string, revision: number, digest: string,
  decision: "confirmed" | "rejected"): Promise<ModelPlan> {
  return modelPlan(await request(`/v1/research-tasks/${encodeURIComponent(taskId)}/model-plan/decision`,
    jsonPost({ revision, digest, decision })));
}

/**
 * Re-bind the pending plan to the currently authorized account.
 *
 * A plan keeps the budget account it was created with. When that account is
 * blocked or used up, confirming fails with PLAN_AUTHORIZATION_DENIED even
 * though the workspace has a fresh authorization. Revising the plan with
 * unchanged content makes the server re-issue consent against the active
 * account and bump the revision, which is the only supported recovery path.
 */
export async function rebindModelPlan(taskId: string, revision: number, content: PlanContent): Promise<ModelPlan> {
  return modelPlan(await request(`/v1/research-tasks/${encodeURIComponent(taskId)}/plan`, jsonPost({ revision, content })));
}

export type PlanBudget = { max_rounds: number; max_results: number; timeout_seconds: number };
export type ProfileFact = { statement: string; evidence_status: "self_reported" | "insufficient"; excerpt: string | null };
export type ProfileInput = {
  goal: string; profile: ProfileFact[];
  job: { title: string; text: string; origin: "user_pasted_text" };
  source_urls: string[]; budget: PlanBudget;
};
export type PlanContent = {
  research_questions: string[]; gap_questions: string[]; source_urls: string[]; budget: PlanBudget;
};
export type PlanRevision = {
  revision: number; status: "pending_confirmation" | "confirmed" | "rejected"; content: PlanContent;
};
export type ProfilePlan = {
  task_id: string; run_id: string; generation: number; task_status: string;
  snapshot: { schema_version: "profile-plan-v1"; request: ProfileInput; plan: PlanRevision; preparation?: PreparationBinding };
  source_coverage?: { total: number; covered: number; uncovered_lines: number[] } | null;
  digest: string; history?: PlanRevision[];
};
export type PreparationBinding = {
  retrieval_strategy: "published-keyword-v1";
  draft_id: string; draft_digest: string;
  role_id: string; role_revision: number;
  profile_version_id: string; profile_revision: number;
  deliverables: PreparationDeliverable[]; time_budget_seconds: 600 | 1200 | 1800;
  source_version_ids: string[];
  background_fragments_total?: number;
};
export type PlanRequestIdentity = { taskId: string; payloadKey: string };

export function resolvePlanIdentity(previous: PlanRequestIdentity | null, input: ProfileInput,
  createId: () => string = () => crypto.randomUUID()): PlanRequestIdentity {
  const payloadKey = JSON.stringify(input);
  return previous?.payloadKey === payloadKey ? previous : { taskId: createId(), payloadKey };
}

function integer(value: unknown, min: number, max: number): number {
  if (typeof value !== "number" || !Number.isInteger(value) || value < min || value > max) throw new Error("Invalid response");
  return value;
}
function strings(value: unknown, min: number, max: number, length: number): string[] {
  if (!Array.isArray(value) || value.length < min || value.length > max ||
      !value.every((v) => string(v) && v.trim().length > 0 && v.length <= length)) throw new Error("Invalid response");
  return value;
}
function budget(value: unknown): PlanBudget {
  const b = record(value);
  return { max_rounds: integer(b.max_rounds, 1, 1), max_results: integer(b.max_results, 1, 10),
    timeout_seconds: integer(b.timeout_seconds, 1, 1800) };
}
function planContent(value: unknown): PlanContent {
  const c = record(value);
  return { research_questions: strings(c.research_questions, 1, 8, 500), gap_questions: strings(c.gap_questions, 1, 8, 500),
    source_urls: strings(c.source_urls, 1, 3, 2048), budget: budget(c.budget) };
}
function planRevision(value: unknown): PlanRevision {
  const p = record(value);
  if (p.status !== "pending_confirmation" && p.status !== "confirmed" && p.status !== "rejected") throw new Error("Invalid response");
  return { revision: integer(p.revision, 1, 20), status: p.status, content: planContent(p.content) };
}
function profileInput(value: unknown): ProfileInput {
  const r = record(value);
  const j = record(r.job);
  if (!string(r.goal) || !r.goal.trim() || r.goal.length > 4000 || !string(j.title) || !j.title.trim() || j.title.length > 120 ||
      !string(j.text) || !j.text.trim() || j.text.length > 12000 || j.origin !== "user_pasted_text" ||
      !Array.isArray(r.profile) || r.profile.length < 1 || r.profile.length > 12) throw new Error("Invalid response");
  const profile = r.profile.map((value): ProfileFact => {
    const f = record(value);
    if (!string(f.statement) || !f.statement.trim() || f.statement.length > 500 ||
        (f.evidence_status !== "self_reported" && f.evidence_status !== "insufficient") ||
        (f.excerpt !== null && (!string(f.excerpt) || !f.excerpt.includes(f.statement) || f.excerpt.length > 1000))) throw new Error("Invalid response");
    return { statement: f.statement, evidence_status: f.evidence_status, excerpt: f.excerpt as string | null };
  });
  return { goal: r.goal, profile, job: { title: j.title, text: j.text, origin: j.origin },
    source_urls: strings(r.source_urls, 1, 3, 2048), budget: budget(r.budget) };
}
function profilePlan(value: unknown): ProfilePlan {
  const d = record(value);
  const s = record(d.snapshot);
  if (!string(d.task_id) || !string(d.run_id) || !string(d.task_status) || !TASK_STATUSES.has(d.task_status) ||
      !string(d.digest) || !/^[a-f0-9]{64}$/.test(d.digest) || s.schema_version !== "profile-plan-v1") throw new Error("Invalid response");
  if (d.history !== undefined && !Array.isArray(d.history)) throw new Error("Invalid response");
  const request = profileInput(s.request);
  const plan = planRevision(s.plan);
  const preparation = s.preparation === undefined ? undefined : preparationBinding(s.preparation, request, plan);
  return { task_id: d.task_id, run_id: d.run_id, generation: integer(d.generation, 1, Number.MAX_SAFE_INTEGER),
    task_status: d.task_status, digest: d.digest,
    snapshot: { schema_version: s.schema_version, request, plan, ...(preparation ? { preparation } : {}) },
    ...(Array.isArray(d.history) ? { history: d.history.map(planRevision) } : {}) };
}
function preparationBinding(value: unknown, request: ProfileInput, plan: PlanRevision | PlanContent): PreparationBinding {
  const p = record(value);
  const content = "content" in plan ? plan.content : plan;
  if (p.retrieval_strategy !== "published-keyword-v1" ||
      !string(p.draft_id) || !UUID.test(p.draft_id) || !string(p.role_id) || !UUID.test(p.role_id) ||
      !string(p.profile_version_id) || !UUID.test(p.profile_version_id) ||
      (p.time_budget_seconds !== 600 && p.time_budget_seconds !== 1200 && p.time_budget_seconds !== 1800) ||
      !Array.isArray(p.deliverables) || p.deliverables.length < 1 || p.deliverables.length > 3 ||
      !p.deliverables.every((item) => ["gap_report", "skill_recommendations", "interview_checklist"].includes(item)) ||
      new Set(p.deliverables).size !== p.deliverables.length) throw new Error("Invalid response");
  const sourceIds = strings(p.source_version_ids, 1, 3, 36);
  if (!sourceIds.every((id) => UUID.test(id)) || new Set(sourceIds).size !== sourceIds.length ||
      sourceIds.length !== request.source_urls.length ||
      request.budget.timeout_seconds !== p.time_budget_seconds ||
      request.budget.max_rounds !== content.budget.max_rounds ||
      request.budget.max_results !== content.budget.max_results ||
      request.budget.timeout_seconds !== content.budget.timeout_seconds ||
      JSON.stringify(request.source_urls) !== JSON.stringify(content.source_urls)) throw new Error("Invalid response");
  return { retrieval_strategy: "published-keyword-v1", draft_id: p.draft_id, draft_digest: sha256(p.draft_digest),
    role_id: p.role_id, role_revision: integer(p.role_revision, 1, 100000),
    profile_version_id: p.profile_version_id, profile_revision: integer(p.profile_revision, 1, 100000),
    deliverables: p.deliverables as PreparationDeliverable[], time_budget_seconds: p.time_budget_seconds,
    source_version_ids: sourceIds,
    ...(p.background_fragments_total === undefined ? {} : { background_fragments_total: integer(p.background_fragments_total, request.profile.length, Number.MAX_SAFE_INTEGER) }) };
}
function jsonPost(body: unknown): RequestInit {
  return { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) };
}
export async function createProfilePlan(taskId: string, input: ProfileInput): Promise<ProfilePlan> {
  return profilePlan(await request("/v1/research-plans", jsonPost({ task_id: taskId, input })));
}
export async function fetchProfilePlan(taskId: string): Promise<ProfilePlan> {
  return profilePlan(await request(`/v1/research-tasks/${encodeURIComponent(taskId)}/plan`));
}
export async function fetchResearchPlan(taskId: string, signal?: AbortSignal): Promise<ProfilePlan | ModelPlan> {
  const raw = await request(`/v1/research-tasks/${encodeURIComponent(taskId)}/plan`, { signal });
  const document = record(raw);
  return record(document.snapshot).schema_version === "profile-plan-v2" ? modelPlan(raw) : profilePlan(raw);
}
export function isModelPlan(plan: ProfilePlan | ModelPlan): plan is ModelPlan {
  return plan.snapshot.schema_version === "profile-plan-v2";
}
export async function convertPreparationPlan(id: string, digest: string, useModel = true): Promise<ProfilePlan | ModelPlan> {
  const body = useModel ? { digest } : { digest, use_model: false };
  const raw = await request(`/v1/interview-preparation-plans/${encodeURIComponent(id)}/research-plan`, jsonPost(body));
  const document = record(raw);
  const result = record(document.snapshot).schema_version === "profile-plan-v2" ? modelPlan(raw) : profilePlan(raw);
  if ((!useModel && isModelPlan(result)) || !UUID.test(result.task_id) || !UUID.test(result.run_id) ||
      result.snapshot.preparation?.draft_id !== id || result.snapshot.preparation.draft_digest !== digest) {
    throw new Error("Invalid response");
  }
  return result;
}
export async function reviseProfilePlan(taskId: string, revision: number, content: PlanContent): Promise<ProfilePlan> {
  return profilePlan(await request(`/v1/research-tasks/${encodeURIComponent(taskId)}/plan`, jsonPost({ revision, content })));
}
export async function decideProfilePlan(taskId: string, revision: number, digest: string, decision: "confirmed" | "rejected"): Promise<ProfilePlan> {
  return profilePlan(await request(`/v1/research-tasks/${encodeURIComponent(taskId)}/plan/decision`, jsonPost({ revision, digest, decision })));
}
