import { API_CREDENTIALS, API_ORIGIN } from "./api-credentials.ts";
import { readFetch } from "./read-retry.ts";

export class DiagnosticApiError extends Error {
  readonly status: number;
  readonly code: string;
  constructor(status: number, code: string) {
    super("Diagnostic API returned " + status + ": " + code);
    this.status = status;
    this.code = code;
  }
}
export type DiagnosticInput = {
  job: { job_id: string; title: string; text: string; origin: "user_pasted_text"; company?: string | null; location?: string | null };
  facts: Array<{ fact_id: string; statement: string; evidence_status: "self_reported" | "insufficient"; excerpt: string | null; origin: "user_entered" }>;
};
export type Requirement = {
  requirement_id: string; normalized_text: string; category: string; priority: string;
  extraction_status: string; decision: "accepted" | "excluded"; exclusion_reason: string | null;
  unknowns: string[]; job_evidence: { evidence_id: string; quote: string; line_start: number; line_end: number };
};
export type DiagnosticSession = {
  session_id: string; state: "draft" | "reviewed" | "confirmed" | "executed"; revision: number; review_digest: string;
  snapshot: { request: DiagnosticInput; snapshot_digest: string };
  review: { extraction_outcome: string; coverage_note: string; requirements: Requirement[] };
};
export type DiagnosticSummary = { session_id: string; state: DiagnosticSession["state"]; title: string; company: string | null; location: string | null; updated_at: string };
export type DiagnosticList = { items: DiagnosticSummary[]; has_more: boolean };
export type DiagnosticResult = {
  schema_version: "single-job-diagnostic-v1"; headline: string; outcome: "complete" | "partial" | "blocked";
  coverage: { accepted: number; assessed: number; unassessed: number };
  findings: Array<{ requirement_id: string; position: string; statement: string }>;
  snapshot: DiagnosticSession["snapshot"];
  review: DiagnosticSession["review"] & { confirmed_digest: string };
  personal_evidence: Array<{ evidence_id: string; fact_id: string }>;
  assessments: Array<{ assessment_id: string; requirement_id: string; relation: string; support_level: string; personal_evidence_ids: string[]; explanation: string; unknowns: string[] }>;
  limitations: string[];
  actions: Array<{ action_id: string; title: string; action_type: string; target_requirement_ids: string[]; basis_evidence_ids: string[]; why_now: string; action: string; completion_evidence: string; priority: string }>;
  no_actions_reason: string | null;
};
type JsonRecord = Record<string, unknown>;
function record(value: unknown): JsonRecord {
  if (typeof value !== "object" || value === null || Array.isArray(value)) throw new Error("岗位分析服务返回了无法识别的数据。");
  return value as JsonRecord;
}
function string(value: unknown): value is string { return typeof value === "string"; }
function parseSession(value: unknown): DiagnosticSession {
  const d = record(value), review = record(d.review), snapshot = record(d.snapshot), request = record(snapshot.request), job = record(request.job);
  if (!string(d.session_id) || !string(d.state) || !Number.isInteger(d.revision) || !string(d.review_digest) || !string(snapshot.snapshot_digest) ||
      !string(job.title) || !string(job.text) || !Array.isArray(request.facts) || !Array.isArray(review.requirements) || !string(review.extraction_outcome)) throw new Error("岗位分析服务返回了不完整的审阅数据。");
  const requirements = review.requirements.map((raw): Requirement => {
    const r = record(raw), evidence = record(r.job_evidence);
    if (!string(r.requirement_id) || !string(r.normalized_text) || !string(r.category) || !string(r.priority) || !string(r.extraction_status) ||
        (r.decision !== "accepted" && r.decision !== "excluded") || !string(evidence.evidence_id) || !string(evidence.quote) || !Array.isArray(r.unknowns)) throw new Error("需求数据无效。");
    return { requirement_id: r.requirement_id, normalized_text: r.normalized_text, category: r.category, priority: r.priority,
      extraction_status: r.extraction_status, decision: r.decision, exclusion_reason: string(r.exclusion_reason) ? r.exclusion_reason : null,
      unknowns: r.unknowns.filter(string), job_evidence: { evidence_id: evidence.evidence_id, quote: evidence.quote, line_start: Number(evidence.line_start), line_end: Number(evidence.line_end) } };
  });
  return { session_id: d.session_id, state: d.state as DiagnosticSession["state"], revision: Number(d.revision), review_digest: d.review_digest,
    snapshot: snapshot as DiagnosticSession["snapshot"], review: { extraction_outcome: review.extraction_outcome, coverage_note: string(review.coverage_note) ? review.coverage_note : "", requirements } };
}
function parseResult(value: unknown): DiagnosticResult {
  const d = record(value);
  if (d.schema_version !== "single-job-diagnostic-v1" || !string(d.headline) || !["complete", "partial", "blocked"].includes(String(d.outcome)) ||
      !Array.isArray(d.assessments) || !Array.isArray(d.actions) || !Array.isArray(d.personal_evidence) || !Array.isArray(d.findings)) throw new Error("分析结果数据无效。");
  return d as DiagnosticResult;
}
async function request(path: string, init?: RequestInit): Promise<unknown> {
  const response = await readFetch(API_ORIGIN + path, {
    ...init,
    cache: "no-store",
    credentials: API_CREDENTIALS,
  });
  const body: unknown = await response.json();
  if (!response.ok) { const error = record(record(body).error); throw new DiagnosticApiError(response.status, string(error.code) ? error.code : "REQUEST_FAILED"); }
  return body;
}
const post = (body?: unknown): RequestInit => ({ method: "POST", headers: { "Content-Type": "application/json" }, ...(body === undefined ? {} : { body: JSON.stringify(body) }) });
export async function createDiagnostic(input: DiagnosticInput) { return parseSession(await request("/v1/diagnostics", post(input))); }
export async function fetchDiagnosticSessions(offset = 0): Promise<DiagnosticList> {
  const data = record(await request("/v1/diagnostics?limit=50&offset=" + offset));
  if (!Array.isArray(data.items) || typeof data.has_more !== "boolean") throw new Error("分析记录数据无效。");
  const items = data.items.map((value): DiagnosticSummary => {
    const item = record(value);
    if (!string(item.session_id) || !string(item.title) || !string(item.updated_at) || !Number.isFinite(Date.parse(item.updated_at)) ||
        !["draft", "reviewed", "confirmed", "executed"].includes(String(item.state))) throw new Error("分析记录数据无效。");
    if (!(item.company === null || string(item.company)) || !(item.location === null || string(item.location))) throw new Error("分析记录数据无效。");
    return { session_id: item.session_id, title: item.title, company: item.company, location: item.location, updated_at: item.updated_at, state: item.state as DiagnosticSession["state"] };
  });
  return { items, has_more: data.has_more };
}
export async function fetchDiagnostic(id: string) { return parseSession(await request("/v1/diagnostics/" + encodeURIComponent(id))); }
export async function reviseDiagnostic(id: string, digest: string, changes: Record<string, object>) {
  return parseSession(await request("/v1/diagnostics/" + encodeURIComponent(id) + "/review", { method: "PATCH", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ expected_digest: digest, changes }) }));
}
export async function transitionDiagnostic(id: string, action: "reviewed" | "confirmed" | "execute", digest: string) {
  await request("/v1/diagnostics/" + encodeURIComponent(id) + "/" + action, post({ expected_digest: digest }));
  return fetchDiagnostic(id);
}
export async function fetchDiagnosticResult(id: string) { return parseResult(await request("/v1/diagnostics/" + encodeURIComponent(id) + "/result")); }
