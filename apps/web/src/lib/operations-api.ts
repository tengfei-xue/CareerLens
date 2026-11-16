const API_ORIGIN = "http://127.0.0.1:8000";
const STATUSES = new Set(["queued", "running", "waiting_user", "paused", "retry_wait", "reconciling", "succeeded", "partial", "failed", "cancelled"]);
export type OperationsAccess = { allowed: boolean; scope: "current_workspace"; identity_mode: "controlled_local" };
export type OperationsSnapshot = {
  schema_version: "cr-operations-v1"; scope: "current_workspace"; identity_mode: "controlled_local";
  checked_at: string; window_hours: 24;
  tasks: { total: number; counts: Record<string, number> };
  runs: { active_leases: number; expired_leases: number; failed_24h: number; reconciling: number; retry_wait: number };
  outbox: { pending: number; claimed: number; expired_claims: number; retry_wait: number; ready: number; oldest_pending_at: string | null };
  ingestion: { sources: number; versions: number; indexing: number; failed: number };
  services: { api: "ready"; database: "ready"; redis: "ready" | "unavailable"; worker_heartbeat: "unknown" };
  connections: { recruitment: "not_configured"; learning_search: "not_configured" };
  access_audit: "not_configured";
};
export class OperationsApiError extends Error {
  readonly status: number;
  constructor(status: number) { super("运行管理请求未完成"); this.status = status; }
}
function object(value: unknown): value is Record<string, unknown> {
  return Boolean(value) && typeof value === "object" && !Array.isArray(value);
}
function count(value: unknown): value is number { return Number.isSafeInteger(value) && Number(value) >= 0; }
function date(value: unknown): value is string {
  return typeof value === "string" && /(?:Z|[+-]\d\d:\d\d)$/.test(value) && Number.isFinite(Date.parse(value));
}
async function read(path: string, signal?: AbortSignal): Promise<unknown> {
  const timeout = AbortSignal.timeout(20000);
  const response = await fetch(API_ORIGIN + path, { cache: "no-store", credentials: "omit",
    signal: signal ? AbortSignal.any([signal, timeout]) : timeout });
  if (!response.ok) throw new OperationsApiError(response.status);
  return response.json();
}
export async function fetchOperationsAccess(signal?: AbortSignal): Promise<OperationsAccess> {
  const body = await read("/v1/admin/access", signal);
  if (!object(body) || typeof body.allowed !== "boolean" || body.scope !== "current_workspace" || body.identity_mode !== "controlled_local") throw new OperationsApiError(0);
  return { allowed: body.allowed, scope: body.scope, identity_mode: body.identity_mode };
}
export async function fetchOperations(signal?: AbortSignal): Promise<OperationsSnapshot> {
  const body = await read("/v1/admin/operations", signal);
  const invalid = () => new OperationsApiError(0);
  if (!object(body) || body.schema_version !== "cr-operations-v1" || body.scope !== "current_workspace" || body.identity_mode !== "controlled_local" ||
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
      Number(outbox.claimed) + Number(outbox.expired_claims) + Number(outbox.retry_wait) + Number(outbox.ready) !== outbox.pending) throw invalid();
  if (!object(body.services) || body.services.api !== "ready" || body.services.database !== "ready" ||
      !["ready", "unavailable"].includes(String(body.services.redis)) || body.services.worker_heartbeat !== "unknown" ||
      !object(body.connections) || body.connections.recruitment !== "not_configured" || body.connections.learning_search !== "not_configured" || body.access_audit !== "not_configured") throw invalid();
  return body as unknown as OperationsSnapshot;
}
export function operationsErrorMessage(error: unknown): string {
  if (error instanceof OperationsApiError) {
    if (error.status === 403) return "当前账号没有管理员权限，或权限已被撤销。";
    if (error.status === 404) return "当前服务未启用运行管理，请检查本机工作区配置与服务版本。";
    if (error.status === 429) return "已有运行检查正在进行，请稍后重试。";
    if (error.status === 0) return "运行数据校验未通过，请刷新重试。";
  }
  return "暂时无法读取运行状态，请检查服务连接后重试。";
}
