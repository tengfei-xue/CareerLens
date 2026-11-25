import { API_CREDENTIALS, API_ORIGIN } from "./api-credentials.ts";

const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;
export const sourceKinds = ["jd", "personal_file", "web", "paper", "repository"] as const;
export type SourceKind = (typeof sourceKinds)[number];
export type SourceItem = {
  id: string;
  display_name: string;
  kind: SourceKind;
  url: string | null;
  access_scope: "private" | "workspace";
  status: "pending" | "active" | "disabled";
  updated_at: string;
  active_version: null | {
    id: string;
    index_status: "pending" | "indexing" | "ready" | "failed" | "deleted";
    fetched_at: string;
    published_at: string | null;
    commit_sha: string | null;
  };
};
export type SourcePage = { items: SourceItem[]; total: number; limit: number; offset: number; kinds: Array<{ kind: SourceKind; count: number }> };
export type SourceFilters = {
  query?: string;
  kind?: SourceKind;
  accessScope?: "all" | "private" | "workspace";
  status?: "active" | "disabled" | "all";
  sort?: "updated_desc" | "name_asc" | "name_desc";
  offset?: number;
  signal?: AbortSignal;
};

function object(value: unknown): Record<string, unknown> {
  if (!value || typeof value !== "object" || Array.isArray(value)) throw new Error("资料列表格式无法识别");
  return value as Record<string, unknown>;
}
function isSourceUrl(value: unknown): value is string {
  if (typeof value !== "string") return false;
  try {
    const url = new URL(value);
    return (url.protocol === "http:" || url.protocol === "https:") && !url.username && !url.password;
  } catch {
    return false;
  }
}
function source(value: unknown): SourceItem {
  const row = object(value);
  if (typeof row.id !== "string" || !UUID.test(row.id) || typeof row.display_name !== "string" || !row.display_name ||
      !sourceKinds.includes(row.kind as SourceKind) || !(row.url === null || isSourceUrl(row.url)) ||
      !["private", "workspace"].includes(String(row.access_scope)) || !["pending", "active", "disabled"].includes(String(row.status)) ||
      typeof row.updated_at !== "string" || !Number.isFinite(Date.parse(row.updated_at))) throw new Error("资料列表格式无法识别");
  let activeVersion: SourceItem["active_version"] = null;
  if (row.active_version !== null) {
    const version = object(row.active_version);
    if (typeof version.id !== "string" || !UUID.test(version.id) ||
        !["pending", "indexing", "ready", "failed", "deleted"].includes(String(version.index_status)) ||
        typeof version.fetched_at !== "string" || !Number.isFinite(Date.parse(version.fetched_at)) ||
        !(version.published_at === null || typeof version.published_at === "string") ||
        !(version.commit_sha === null || typeof version.commit_sha === "string")) throw new Error("资料版本格式无法识别");
    activeVersion = version as SourceItem["active_version"];
  }
  return { id: row.id, display_name: row.display_name, kind: row.kind as SourceKind, url: row.url as string | null,
    access_scope: row.access_scope as SourceItem["access_scope"], status: row.status as SourceItem["status"],
    updated_at: row.updated_at, active_version: activeVersion };
}

export async function fetchSources(filters: SourceFilters = {}): Promise<SourcePage> {
  const params = new URLSearchParams({ limit: "25", offset: String(filters.offset ?? 0) });
  if (filters.query?.trim()) params.set("q", filters.query.trim());
  if (filters.kind) params.set("kind", filters.kind);
  if (filters.accessScope) params.set("access_scope", filters.accessScope);
  if (filters.status) params.set("status", filters.status);
  if (filters.sort) params.set("sort", filters.sort);
  const response = await fetch(`${API_ORIGIN}/v1/sources?${params}`, {
    cache: "no-store", credentials: API_CREDENTIALS,
    signal: filters.signal ? AbortSignal.any([filters.signal, AbortSignal.timeout(8000)]) : AbortSignal.timeout(8000),
  });
  if (!response.ok) throw new Error("暂时无法读取学习资料");
  const data = object(await response.json());
  if (!Array.isArray(data.items) || !Array.isArray(data.kinds) ||
      !Number.isSafeInteger(data.total) || !Number.isSafeInteger(data.limit) || !Number.isSafeInteger(data.offset)) throw new Error("资料列表格式无法识别");
  const items = data.items.map(source);
  const counts = data.kinds.map((item) => {
    const row = object(item);
    if (!sourceKinds.includes(row.kind as SourceKind) || !Number.isSafeInteger(row.count) || Number(row.count) < 0) throw new Error("资料类型统计格式无法识别");
    return { kind: row.kind as SourceKind, count: Number(row.count) };
  });
  return { items, total: Number(data.total), limit: Number(data.limit), offset: Number(data.offset), kinds: counts };
}
