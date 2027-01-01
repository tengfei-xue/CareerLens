import { API_CREDENTIALS, API_ORIGIN } from "./api-credentials.ts";
import { readFetch } from "./read-retry.ts";
import { matchesSection } from "./report-focus.ts";
import type { GapSelection, ScheduleItem } from "./preparation-schedule-api.ts";
import type { DiagnosticGap, DiagnosticSnapshot, DimensionSummary, RoleDiagnostic } from "./diagnostics-aggregate.ts";
import { validComparisonRequirements, type RoleRequirement } from "./roles-api.ts";

type DiagnosticRequirement = RoleRequirement & { requirement_sha256: string };
type AggregateRole = { role_revision?: number; requirements?: DiagnosticRequirement[]; role_id: string; title: string | null; company: string | null; location: string | null; score: number | null; hits: number; gaps: number; total: number };
type AggregateDimension = { id: string; label: string; short: string; my_score: number | null; avg_requirement: number | null; requirement_count: number; role_count: number };
type AggregateGap = { key: string; text: string; dimension: string; dimension_label: string; role_ids: string[]; role_titles: string[]; row_keys: string[]; priority: "high" | "medium"; prep_suggestion: string | null };
export type DiagnosticsAggregate = { profile_revision?: number; dimensions: AggregateDimension[]; gaps: AggregateGap[]; roles: AggregateRole[]; kpis: { score: number | null; role_count: number; hits: number; total: number; coverage: number | null } };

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
async function request(path: string, body?: unknown, signal?: AbortSignal): Promise<unknown> {
  const response = await readFetch(API_ORIGIN + path, {
    method: body ? "POST" : "GET", cache: "no-store", credentials: API_CREDENTIALS,
    ...(body ? { headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) } : {}),
  }, { timeoutMs: 10000, signal });
  if (!response.ok) throw new Error("诊断服务暂时无法读取");
  return response.json();
}
export async function fetchDiagnosticsAggregate(signal?: AbortSignal, includeRequirements = false): Promise<DiagnosticsAggregate> {
  const path = "/v1/diagnostics/aggregate" + (includeRequirements ? "?include_requirements=true" : "");
  const data = object(await request(path, undefined, signal));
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
    const requirements = row.requirements;
    if (includeRequirements && (!validComparisonRequirements(requirements) ||
        !requirements.every((item) => /^[0-9a-f]{64}$/.test(String(object(item).requirement_sha256))))) {
      throw new Error("岗位对照数据格式无法识别");
    }
    return { ...(Number.isSafeInteger(row.role_revision) ? { role_revision: row.role_revision as number } : {}), ...(includeRequirements ? { requirements: requirements as DiagnosticRequirement[] } : {}), role_id: text(row.role_id)!, title: text(row.title, true), company: text(row.company, true), location: text(row.location, true), score: count(row.score, true), hits: count(row.hits)!, gaps: count(row.gaps)!, total: count(row.total)! };
  });
  const kpis = object(data.kpis);
  return { ...(Number.isSafeInteger(data.profile_revision) ? { profile_revision: data.profile_revision as number } : {}), dimensions, gaps, roles, kpis: { score: count(kpis.score, true), role_count: count(kpis.role_count)!, hits: count(kpis.hits)!, total: count(kpis.total)!, coverage: count(kpis.coverage, true) } };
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
  const gaps = aggregate.gaps.flatMap((row): DiagnosticGap[] => {
    const selected = row.role_ids.filter((id) => roleIds.has(id));
    if (!selected.length) return [];
    return [{
      key: row.key, text: row.text, dimension: row.dimension as DiagnosticGap["dimension"], dimensionLabel: row.dimension_label,
      roleIds: selected,
      roleTitles: row.role_titles.filter((_, index) => roleIds.has(row.role_ids[index]!)),
      rowKeys: row.row_keys.filter((key) => selected.includes(key.split(":")[0]!)),
      priority: selected.length >= 2 ? "high" : "medium",
      ...(row.prep_suggestion?.trim() ? { prepSuggestion: row.prep_suggestion } : {}),
    }];
  }).sort((left, right) => right.roleIds.length - left.roleIds.length);
  const roles = aggregate.roles.filter((role) => roleIds.has(role.role_id));
  if (roles.length === aggregate.roles.length) {
    const { score, hits, total, coverage } = aggregate.kpis;
    return { summaries, gaps, kpis: { score, hits, total, coverage, roleCount: roles.length } };
  }
  const scored = roles.filter((role) => role.score !== null);
  const hits = roles.reduce((sum, role) => sum + role.hits, 0);
  const total = roles.reduce((sum, role) => sum + role.total, 0);
  return { summaries, gaps, kpis: { score: scored.length ? Math.round(scored.reduce((sum, role) => sum + role.score!, 0) / scored.length) : null, roleCount: roles.length, hits, total, coverage: total ? Math.round(hits / total * 100) : null } };
}

export function snapshotFromAggregate({ kpis }: NonNullable<ReturnType<typeof scopedAggregate>>, scope: string): Omit<DiagnosticSnapshot, "id" | "at"> {
  return { score: kpis.score, roles: kpis.roleCount, hits: kpis.hits, gaps: kpis.total - kpis.hits, scope };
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

export function bindDiagnosticGaps(
  roles: DiagnosticsAggregate["roles"], gaps: DiagnosticGap[],
  items: Pick<ScheduleItem, "focus" | "section_kind" | "title" | "id">[],
) {
  const requirements = new Map<string, GapSelection>();
  for (const role of roles) {
    for (const row of role.requirements ?? []) {
      if (row.soft_skill || row.constraint || row.status !== "not_mentioned") continue;
      requirements.set(role.role_id + ":" + row.line, {
        role_id: role.role_id, requirement_line: row.line, requirement_sha256: row.requirement_sha256,
      });
    }
  }
  const existing = new Set(items.flatMap((item) => item.focus && matchesSection(item, "gap_report")
    ? [item.focus.role_id + ":" + item.focus.requirement_sha256] : []));
  const addedGapKeys = new Set<string>();
  const pending = new Map<string, GapSelection[]>();
  for (const gap of gaps) {
    const missing = new Map<string, GapSelection>();
    for (const key of gap.rowKeys) {
      const row = requirements.get(key);
      if (!row || !gap.roleIds.includes(row.role_id)) continue;
      const focus = row.role_id + ":" + row.requirement_sha256;
      if (!existing.has(focus)) missing.set(focus, row);
    }
    if (!gap.rowKeys.length || gap.rowKeys.some((key) => !requirements.has(key))) continue;
    if (!missing.size) addedGapKeys.add(gap.key);
    else pending.set(gap.key, [...missing.values()]);
  }
  return { addedGapKeys, pending };
}
