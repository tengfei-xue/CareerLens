import { API_CREDENTIALS, API_ORIGIN } from "./api-credentials.ts";
import { readFetch } from "./read-retry.ts";
import { matchRows, type RoleMatchRow } from "./role-view.ts";
import type { DiagnosticGap, DiagnosticSnapshot, DimensionSummary, RoleDiagnostic } from "./diagnostics-aggregate.ts";
import type { RoleRequirement } from "./roles-api.ts";

type AggregateRole = { role_id: string; title: string | null; company: string | null; location: string | null; score: number | null; hits: number; gaps: number; total: number };
type AggregateDimension = { id: string; label: string; short: string; my_score: number | null; avg_requirement: number | null; requirement_count: number; role_count: number };
type AggregateGap = { key: string; text: string; dimension: string; dimension_label: string; role_ids: string[]; role_titles: string[]; row_keys: string[]; priority: "high" | "medium"; prep_suggestion: string | null };
export type DiagnosticsAggregate = { dimensions: AggregateDimension[]; gaps: AggregateGap[]; roles: AggregateRole[]; kpis: { score: number | null; role_count: number; hits: number; total: number; coverage: number | null } };

function object(value: unknown): Record<string, unknown> {
  if (!value || typeof value !== "object" || Array.isArray(value)) throw new Error("诊断数据格式无法识别");
  return value as Record<string, unknown>;
}
function count(value: unknown, nullable = false): number | null {
  if (nullable && value === null) return null;
  if (!Number.isSafeInteger(value) || (value as number) < 0) throw new Error("诊断数据格式无法识别");
  return value as number;
}
function text(value: unknown, nullable = false): string | null {
  if (nullable && value === null) return null;
  if (typeof value !== "string") throw new Error("诊断数据格式无法识别");
  return value;
}
function stringList(value: unknown): string[] {
  if (!Array.isArray(value) || value.some((item) => typeof item !== "string")) throw new Error("诊断数据格式无法识别");
  return value as string[];
}
async function request(path: string, body?: unknown): Promise<unknown> {
  const response = await readFetch(API_ORIGIN + path, {
    method: body ? "POST" : "GET", cache: "no-store", credentials: API_CREDENTIALS,
    ...(body ? { headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) } : {}),
  }, { timeoutMs: 10000 });
  if (!response.ok) throw new Error("诊断服务暂时无法读取");
  return response.json();
}
export async function fetchDiagnosticsAggregate(signal?: AbortSignal): Promise<DiagnosticsAggregate> {
  const data = object(await request("/v1/diagnostics/aggregate"));
  if (data.schema_version !== "role-diagnostic-aggregate-v1" || !Array.isArray(data.dimensions) || !Array.isArray(data.gaps) || !Array.isArray(data.roles)) throw new Error("诊断数据格式无法识别");
  const dimensions = data.dimensions.map((value): AggregateDimension => {
    const row = object(value);
    return { id: text(row.id)!, label: text(row.label)!, short: text(row.short)!, my_score: count(row.my_score, true), avg_requirement: count(row.avg_requirement, true), requirement_count: count(row.requirement_count)!, role_count: count(row.role_count)! };
  });
  const gaps = data.gaps.map((value): AggregateGap => {
    const row = object(value);
    if (row.priority !== "high" && row.priority !== "medium") throw new Error("诊断数据格式无法识别");
    return { key: text(row.key)!, text: text(row.text)!, dimension: text(row.dimension)!, dimension_label: text(row.dimension_label)!, role_ids: stringList(row.role_ids), role_titles: stringList(row.role_titles), row_keys: stringList(row.row_keys), priority: row.priority, prep_suggestion: text(row.prep_suggestion, true) };
  });
  const roles = data.roles.map((value): AggregateRole => {
    const row = object(value);
    return { role_id: text(row.role_id)!, title: text(row.title, true), company: text(row.company, true), location: text(row.location, true), score: count(row.score, true), hits: count(row.hits)!, gaps: count(row.gaps)!, total: count(row.total)! };
  });
  const kpis = object(data.kpis);
  return { dimensions, gaps, roles, kpis: { score: count(kpis.score, true), role_count: count(kpis.role_count)!, hits: count(kpis.hits)!, total: count(kpis.total)!, coverage: count(kpis.coverage, true) } };
}

export function scopedAggregate(aggregate: DiagnosticsAggregate | null, roleIds: ReadonlySet<string>, diagnostics: Record<string, RoleDiagnostic>): {
  summaries: DimensionSummary[]; gaps: DiagnosticGap[]; kpis: { score: number | null; roleCount: number; hits: number; total: number; coverage: number | null };
} | null {
  if (!aggregate) return null;
  const summaries = aggregate.dimensions.map((row) => {
    const counts = [...roleIds].map((id) => diagnostics[id]?.cells[row.id as keyof RoleDiagnostic["cells"]]).filter(Boolean);
    const requirementCount = counts.reduce((sum, cell) => sum + cell!.rows.length, 0);
    const roleCount = counts.filter((cell) => cell!.rows.length).length;
    const hits = counts.reduce((sum, cell) => sum + cell!.hits, 0);
    return { dimension: row.id, label: row.label, short: row.short, coverage: requirementCount ? Math.round(hits / requirementCount * 100) : null, demand: roleIds.size && requirementCount ? Math.round(roleCount / roleIds.size * 100) : null, requirementCount, roleCount } as DimensionSummary;
  }).filter((row) => row.requirementCount > 0);
  const gaps = aggregate.gaps.filter((gap) => gap.role_ids.some((id) => roleIds.has(id))).map((row): DiagnosticGap => ({
    key: row.key, text: row.text, dimension: row.dimension as DiagnosticGap["dimension"], dimensionLabel: row.dimension_label,
    roleIds: row.role_ids.filter((id) => roleIds.has(id)), roleTitles: row.role_titles, rowKeys: row.row_keys, priority: row.priority,
    ...(row.prep_suggestion?.trim() ? { prepSuggestion: row.prep_suggestion } : {}),
  }));
  const roles = aggregate.roles.filter((role) => roleIds.has(role.role_id));
  const scored = roles.filter((role) => role.score !== null);
  const hits = roles.reduce((sum, role) => sum + role.hits, 0);
  const total = roles.reduce((sum, role) => sum + role.total, 0);
  return { summaries, gaps, kpis: { score: scored.length ? Math.round(scored.reduce((sum, role) => sum + role.score!, 0) / scored.length) : null, roleCount: roles.length, hits, total, coverage: total ? Math.round(hits / total * 100) : null } };
}

export function snapshotFromAggregate(aggregate: DiagnosticsAggregate, scope: string): Omit<DiagnosticSnapshot, "id" | "at"> {
  return { score: aggregate.kpis.score, roles: aggregate.roles.length, hits: aggregate.kpis.hits, gaps: aggregate.kpis.total - aggregate.kpis.hits, scope };
}

function parseSnapshots(value: unknown): DiagnosticSnapshot[] {
  const data = object(value);
  if (!Array.isArray(data.items)) throw new Error("诊断快照格式无法识别");
  return data.items.map((value) => {
    const row = object(value);
    if (typeof row.id !== "string" || !row.id || typeof row.at !== "string" || !Number.isFinite(Date.parse(row.at)) || typeof row.scope !== "string" || !row.scope.trim()) throw new Error("诊断快照格式无法识别");
    return { id: row.id, at: row.at, score: count(row.score, true), roles: count(row.roles)!, hits: count(row.hits)!, gaps: count(row.gaps)!, scope: row.scope };
  });
}
export async function fetchDiagnosticSnapshots(): Promise<DiagnosticSnapshot[]> {
  return parseSnapshots(await request("/v1/diagnostics/snapshots"));
}
export async function recordDiagnosticSnapshot(snapshot: Omit<DiagnosticSnapshot, "id" | "at">): Promise<DiagnosticSnapshot[]> {
  return parseSnapshots(await request("/v1/diagnostics/snapshots", snapshot));
}

export function requirementForGap(diagnostics: Record<string, RoleDiagnostic>, roleId: string, line: number): { roleId: string; requirement: RoleRequirement; row: RoleMatchRow } | null {
  const role = diagnostics[roleId];
  const requirement = role?.requirements.find((item) => item.line === line);
  if (!role || !requirement || requirement.soft_skill || requirement.constraint) return null;
  const row = matchRows([requirement], roleId)[0];
  return row ? { roleId, requirement, row } : null;
}

export function requirementDigestInput(text: string): string {
  return JSON.stringify({ requirement: text });
}

export function requirementItemForGap(scheduleItems: Array<{ id: string; origin: string; focus?: { role_id: string; requirement_sha256: string } }>, gap: DiagnosticGap, diagnostics: Record<string, RoleDiagnostic>, digests: ReadonlyMap<string, string>): { id: string } | undefined {
  for (const key of gap.rowKeys) {
    const [roleId, line] = key.split(":");
    const match = requirementForGap(diagnostics, roleId ?? "", Number(line));
    if (!match) continue;
    const digest = digests.get(requirementDigestInput(match.requirement.text));
    if (!digest) continue;
    const item = scheduleItems.find((item) => item.origin === "requirement" &&
      item.focus?.role_id === match.roleId && item.focus.requirement_sha256 === digest);
    if (item) return item;
  }
  return undefined;
}
