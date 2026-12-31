import { API_CREDENTIALS, API_ORIGIN } from "./api-credentials.ts";
import { readFetch } from "./read-retry.ts";
const STATUSES = new Set(["queued", "running", "waiting_user", "paused", "retry_wait", "reconciling", "succeeded", "partial", "failed", "cancelled"]);
type IdentityMode = "controlled_local" | "local";
export type OperationsAccess = { allowed: boolean; scope: "current_workspace"; identity_mode: IdentityMode };
export type OperationsSnapshot = {
  schema_version: "cr-operations-v1"; scope: "current_workspace"; identity_mode: IdentityMode;
  checked_at: string; window_hours: 24;
  tasks: { total: number; counts: Record<string, number> };
  runs: { active_leases: number; expired_leases: number; failed_24h: number; reconciling: number; retry_wait: number };
  outbox: { pending: number; claimed: number; expired_claims: number; retry_wait: number; ready: number; oldest_pending_at: string | null; oldest_pending_wait_seconds: number };
  queues: Record<string, { pending: number; oldest_wait_seconds: number }>;
  controls: { cancel_pending: number; pause_pending: number; cancel_oldest_wait_seconds: number; pause_oldest_wait_seconds: number };
  reconciling: { count: number; oldest_age_seconds: number };
  model_calls: { succeeded: number; failed: number; unknown: number; in_flight: number; average_seconds: number; max_seconds: number; success_rate: number | null };
  reports: { eligible: number; generated: number; generation_rate: number | null };
  migration: { current: string; expected: string; consistent: boolean };
  ingestion: { sources: number; versions: number; indexing: number; failed: number };
  services: { api: "ready"; database: "ready"; redis: "ready" | "unavailable"; worker_heartbeat: "ready" | "offline" | "unavailable" };
  connections: { recruitment: "not_configured" | "nowcoder_public" | "jobicy_public_engineering" | "jobicy_and_nowcoder_public"; learning_search: "not_configured" | "github_public_repositories" };
  access_audit: "ready" | "not_configured";
};
export class OperationsApiError extends Error {
  readonly status: number;
  constructor(status: number) { super("运行管理请求未完成"); this.status = status; }
}
function object(value: unknown): value is Record<string, unknown> {
  return Boolean(value) && typeof value === "object" && !Array.isArray(value);
}
function identityMode(value: unknown): value is IdentityMode {
  return value === "controlled_local" || value === "local";
}
function count(value: unknown): value is number { return Number.isSafeInteger(value) && Number(value) >= 0; }
function seconds(value: unknown): value is number { return typeof value === "number" && Number.isFinite(value) && value >= 0; }
function rate(value: unknown): value is number | null { return value === null || (seconds(value) && value <= 1); }
function date(value: unknown): value is string {
  return typeof value === "string" && /(?:Z|[+-]\d\d:\d\d)$/.test(value) && Number.isFinite(Date.parse(value));
}
async function read(path: string, signal?: AbortSignal): Promise<unknown> {
  const response = await readFetch(API_ORIGIN + path, { cache: "no-store", credentials: API_CREDENTIALS },
    { timeoutMs: 20000, ...(signal ? { signal } : {}) });
  if (!response.ok) throw new OperationsApiError(response.status);
  return response.json();
}
export async function fetchOperationsAccess(signal?: AbortSignal): Promise<OperationsAccess> {
  const body = await read("/v1/admin/access", signal);
  if (!object(body) || typeof body.allowed !== "boolean" || body.scope !== "current_workspace" || !identityMode(body.identity_mode)) throw new OperationsApiError(0);
  return { allowed: body.allowed, scope: body.scope, identity_mode: body.identity_mode };
}
export async function fetchOperations(signal?: AbortSignal): Promise<OperationsSnapshot> {
  const body = await read("/v1/admin/operations", signal);
  const invalid = () => new OperationsApiError(0);
  if (!object(body) || body.schema_version !== "cr-operations-v1" || body.scope !== "current_workspace" || !identityMode(body.identity_mode) ||
      !date(body.checked_at) || body.window_hours !== 24 || !object(body.tasks) || !object(body.tasks.counts) || !count(body.tasks.total)) throw invalid();
  const counts = body.tasks.counts;
  if (Object.entries(counts).some(([key, value]) => !STATUSES.has(key) || !count(value)) ||
      Object.values(counts).reduce<number>((a, b) => a + Number(b), 0) !== body.tasks.total) throw invalid();
  for (const [key, fields] of Object.entries({
    runs: ["active_leases", "expired_leases", "failed_24h", "reconciling", "retry_wait"],
    outbox: ["pending", "claimed", "expired_claims", "retry_wait", "ready"],
    ingestion: ["sources", "versions", "indexing", "failed"],
  })) {
    const group = body[key];
    if (!object(group) || fields.some((field) => !count(group[field]))) throw invalid();
  }
  const outbox = body.outbox as Record<string, unknown>;
  if ((outbox.oldest_pending_at !== null && !date(outbox.oldest_pending_at)) ||
      (outbox.pending === 0) !== (outbox.oldest_pending_at === null) ||
      !seconds(outbox.oldest_pending_wait_seconds) ||
      Number(outbox.claimed) + Number(outbox.expired_claims) + Number(outbox.retry_wait) + Number(outbox.ready) !== outbox.pending) throw invalid();
  const queues = body.queues;
  if (!object(queues) || !["job_discovery", "learning_refresh"].every((key) => key in queues) ||
      !Object.entries(queues).every(([key, value]) => /^research:research\.run(?:\.delivery)?$/.test(key) || key === "job_discovery" || key === "learning_refresh") ||
      !Object.values(queues).every((value) => object(value) && count(value.pending) && seconds(value.oldest_wait_seconds))) throw invalid();
  const controls = body.controls;
  if (!object(controls) || !["cancel_pending", "pause_pending"].every((key) => count(controls[key])) ||
      !["cancel_oldest_wait_seconds", "pause_oldest_wait_seconds"].every((key) => seconds(controls[key]))) throw invalid();
  const reconciling = body.reconciling;
  if (!object(reconciling) || !count(reconciling.count) || !seconds(reconciling.oldest_age_seconds)) throw invalid();
  const modelCalls = body.model_calls;
  if (!object(modelCalls) || !["succeeded", "failed", "unknown", "in_flight"].every((key) => count(modelCalls[key])) ||
      !seconds(modelCalls.average_seconds) || !seconds(modelCalls.max_seconds) || !rate(modelCalls.success_rate)) throw invalid();
  const reports = body.reports;
  if (!object(reports) || !count(reports.eligible) || !count(reports.generated) || !rate(reports.generation_rate)) throw invalid();
  const migration = body.migration;
  if (!object(migration) || typeof migration.current !== "string" || typeof migration.expected !== "string" ||
      typeof migration.consistent !== "boolean" || migration.consistent !== (migration.current === migration.expected)) throw invalid();
  if (!object(body.services) || body.services.api !== "ready" || body.services.database !== "ready" ||
      !["ready", "unavailable"].includes(String(body.services.redis)) || !["ready", "offline", "unavailable"].includes(String(body.services.worker_heartbeat)) ||
      (body.services.redis === "unavailable" && body.services.worker_heartbeat !== "unavailable") ||
      !object(body.connections) || !["not_configured", "nowcoder_public", "jobicy_public_engineering", "jobicy_and_nowcoder_public"].includes(String(body.connections.recruitment)) || !["not_configured", "github_public_repositories"].includes(String(body.connections.learning_search)) || !["ready", "not_configured"].includes(String(body.access_audit))) throw invalid();
  return body as unknown as OperationsSnapshot;
}
export type AuditAction = "operations_view" | "audit_view";
export type AuditDecision = "allowed" | "denied";
export type AuditEvent = { id: string; created_at: string; action: AuditAction; decision: AuditDecision; role_at_access: "owner" | "admin" | "member"; is_self: boolean };
export type AccessAudit = { schema_version: "cr-access-audit-v1"; scope: "current_workspace"; identity_mode: IdentityMode; checked_at: string; items: AuditEvent[]; next_cursor: string | null };
export async function fetchAccessAudit(options: { cursor?: string; decision?: AuditDecision; action?: AuditAction } = {}, signal?: AbortSignal): Promise<AccessAudit> {
  const query = new URLSearchParams({ limit: "25" });
  if (options.cursor) query.set("cursor", options.cursor);
  if (options.decision) query.set("decision", options.decision);
  if (options.action) query.set("action", options.action);
  const body = await read("/v1/admin/access-audit?" + query, signal);
  const invalid = () => new OperationsApiError(0);
  if (!object(body) || body.schema_version !== "cr-access-audit-v1" || body.scope !== "current_workspace" ||
      !identityMode(body.identity_mode) || !date(body.checked_at) || !Array.isArray(body.items) || body.items.length > 25 ||
      (body.next_cursor !== null && (typeof body.next_cursor !== "string" || !body.next_cursor.length || body.next_cursor.length > 512))) throw invalid();
  const ids = new Set<string>();
  for (const item of body.items) {
    if (!object(item) || typeof item.id !== "string" || !/^[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}$/i.test(item.id) || ids.has(item.id) ||
        !date(item.created_at) || !["operations_view", "audit_view"].includes(String(item.action)) ||
        !["allowed", "denied"].includes(String(item.decision)) || !["owner", "admin", "member"].includes(String(item.role_at_access)) ||
        (item.decision === "denied") !== (item.role_at_access === "member") || typeof item.is_self !== "boolean") throw invalid();
    ids.add(item.id);
  }
  return body as unknown as AccessAudit;
}
export function operationsErrorMessage(error: unknown, context: "operations" | "audit" = "operations"): string {
  if (error instanceof OperationsApiError) {
    if (error.status === 401) return "请登录后访问管理员控制台。";
    if (error.status === 403) return "当前账号没有管理员权限，或权限已被撤销。";
    if (error.status === 404) return context === "audit" ? "当前服务未启用访问审计，请检查本机工作区配置与服务版本。" : "当前服务未启用运行管理，请检查本机工作区配置与服务版本。";
    if (error.status === 429) return "已有运行检查正在进行，请稍后重试。";
    if (error.status === 0) return context === "audit" ? "访问记录校验未通过，请刷新重试。" : "运行数据校验未通过，请刷新重试。";
  }
  return context === "audit" ? "暂时无法读取访问记录，请检查服务连接后重试。" : "暂时无法读取运行状态，请检查服务连接后重试。";
}
