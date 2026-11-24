import { API_CREDENTIALS, API_ORIGIN as ORIGIN } from "./api-credentials.ts";
const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

export type SavedResource = {
  id: string; revision: number; title: string; url: string | null;
  category: string; note: string; tags: string[];
  source_id: string | null; source_version_id: string | null;
  created_at: string; updated_at: string;
};
export type SaveResourceInput = Omit<SavedResource, "id" | "revision" | "created_at" | "updated_at"> & { expected_revision: number };
export type ResourcePage = { items: SavedResource[]; total: number; limit: number; offset: number; categories: Array<{ name: string; count: number }> };
export type ResourceFilters = { query?: string; category?: string; kind?: "link" | "note"; tag?: string; offset?: number };

export class ResourceApiError extends Error {
  readonly status: number;
  readonly code: string | null;
  constructor(status: number, code: string | null = null) {
    super("收藏请求失败");
    this.status = status;
    this.code = code;
  }
}

function object(value: unknown): Record<string, unknown> {
  if (!value || typeof value !== "object" || Array.isArray(value)) throw new Error("收藏数据格式无法识别");
  return value as Record<string, unknown>;
}
function string(value: unknown, max: number): value is string { return typeof value === "string" && value.length <= max; }
function integer(value: unknown, min: number, max: number): value is number { return Number.isSafeInteger(value) && (value as number) >= min && (value as number) <= max; }
export function safeResourceUrl(value: string): boolean {
  try {
    if ([...value].some((char) => char.charCodeAt(0) <= 32 || char.charCodeAt(0) === 127 || char.charCodeAt(0) === 92)) return false;
    const url = new URL(value);
    return ["https:", "http:"].includes(url.protocol) && Boolean(url.hostname) && !url.username && !url.password;
  } catch { return false; }
}
function resource(value: unknown): SavedResource {
  const d = object(value);
  if (!string(d.id, 36) || !UUID.test(d.id) || !integer(d.revision, 1, 100000) ||
      !string(d.title, 160) || !d.title.trim() || !string(d.category, 48) || !string(d.note, 12000) ||
      !(d.url === null || string(d.url, 2048) && safeResourceUrl(d.url)) ||
      (d.url === null && !d.note.trim()) ||
      !Array.isArray(d.tags) || d.tags.length > 8 || d.tags.some((tag) => !string(tag, 32) || !tag.trim()) ||
      ![d.source_id, d.source_version_id].every((id) => id === null || string(id, 36) && UUID.test(id)) ||
      (d.source_id === null) !== (d.source_version_id === null) ||
      ![d.created_at, d.updated_at].every((date) => typeof date === "string" && Number.isFinite(Date.parse(date)))) {
    throw new Error("收藏数据格式无法识别");
  }
  return { id: d.id, revision: d.revision, title: d.title, url: d.url as string | null,
    category: d.category, note: d.note, tags: d.tags as string[], source_id: d.source_id as string | null,
    source_version_id: d.source_version_id as string | null, created_at: d.created_at as string, updated_at: d.updated_at as string };
}

async function request(path: string, init?: RequestInit): Promise<Response> {
  const response = await fetch(ORIGIN + path, { cache: "no-store", credentials: API_CREDENTIALS, signal: AbortSignal.timeout(8000), ...init });
  if (!response.ok) {
    let code: string | null = null;
    try {
      const body = await response.json();
      if (typeof body?.error?.code === "string" && /^[A-Z_]{1,80}$/.test(body.error.code)) code = body.error.code;
    } catch { /* Status remains meaningful for non-JSON responses. */ }
    throw new ResourceApiError(response.status, code);
  }
  return response;
}

export async function fetchSavedResources(filters: ResourceFilters = {}): Promise<ResourcePage> {
  const params = new URLSearchParams({ limit: "25", offset: String(filters.offset ?? 0) });
  if (filters.query?.trim()) params.set("q", filters.query.trim());
  if (filters.category !== undefined) params.set("category", filters.category);
  if (filters.kind) params.set("kind", filters.kind);
  if (filters.tag?.trim()) params.set("tag", filters.tag.trim());
  const data = object(await (await request("/v1/saved-resources?" + params)).json());
  if (!Array.isArray(data.items) || !integer(data.total, 0, Number.MAX_SAFE_INTEGER) ||
      !integer(data.limit, 1, 100) || !integer(data.offset, 0, 10000) || data.items.length > data.limit ||
      data.items.length > data.total || !Array.isArray(data.categories)) throw new Error("收藏列表格式无法识别");
  const categories = data.categories.map((value) => {
    const item = object(value);
    if (!string(item.name, 48) || !integer(item.count, 1, Number.MAX_SAFE_INTEGER)) throw new Error("收藏分类格式无法识别");
    return { name: item.name, count: item.count };
  });
  return { items: data.items.map(resource), total: data.total, limit: data.limit, offset: data.offset, categories };
}
export async function fetchSavedResource(id: string): Promise<SavedResource> {
  if (!UUID.test(id)) throw new Error("收藏编号无效");
  const data = resource(await (await request("/v1/saved-resources/" + id)).json());
  if (data.id !== id) throw new Error("收藏数据格式无法识别");
  return data;
}
export async function saveResource(id: string, input: SaveResourceInput): Promise<SavedResource> {
  if (!UUID.test(id)) throw new Error("收藏编号无效");
  return resource(await (await request("/v1/saved-resources/" + id, {
    method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify(input),
  })).json());
}
export async function removeResource(id: string, revision: number): Promise<void> {
  if (!UUID.test(id) || !integer(revision, 1, 100000)) throw new Error("收藏版本无效");
  await request("/v1/saved-resources/" + id + "?revision=" + revision, { method: "DELETE" });
}

export function resourceErrorMessage(cause: unknown): string {
  if (cause instanceof ResourceApiError) {
    if (cause.code === "SAVED_RESOURCE_DUPLICATE_URL") return "这个链接已在收藏中，请搜索后编辑已有资料。";
    if (cause.status === 409) return "这份资料已在其他位置更新。你的输入已保留，请先查看最新版本再编辑。";
    if (cause.status === 404) return "这份资料已被移除，或当前服务尚未启用收藏功能。";
    if (cause.status === 422) return "资料未能保存，请检查标题、链接及内容长度。";
  }
  return "暂时无法连接收藏服务。你的输入已保留，请检查连接后重试。";
}
