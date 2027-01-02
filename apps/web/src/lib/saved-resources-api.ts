import { API_CREDENTIALS, API_ORIGIN as ORIGIN } from "./api-credentials.ts";
import { readFetch } from "./read-retry.ts";
const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

export type SavedResource = {
  id: string; revision: number; title: string; url: string | null;
  category: string; note: string; tags: string[];
  source_id: string | null; source_version_id: string | null;
  file_name: string | null; file_content_type: string | null; file_size: number | null;
  file_sha256: string | null; file_deleted_at: string | null; file_available: boolean;
  created_at: string; updated_at: string;
  source?: SavedResourceSource;
};
export type SavedResourceSource = "manual" | "discover" | "report";
export type SavedFilePreview = { schema_version: "saved-resource-file-preview-v1"; file_name: string;
  file_size: number; file_sha256: string; preview_text: string; preview_truncated: boolean };
export type SaveResourceInput = Omit<SavedResource,
  "id" | "revision" | "created_at" | "updated_at" | "file_name" | "file_content_type" |
  "file_size" | "file_sha256" | "file_deleted_at" | "file_available" | "source"> & {
    expected_revision: number;
    origin?: SavedResourceSource;
  };
export type ResourcePage = { items: SavedResource[]; total: number; limit: number; offset: number; categories: Array<{ name: string; count: number }> };
export type ResourceSort = "updated_desc" | "title_asc" | "title_desc";
export type ResourceFilters = { query?: string; category?: string; kind?: "link" | "note" | "file"; tag?: string; source?: SavedResourceSource; sort?: ResourceSort; offset?: number; limit?: number };

/* 什么都没改就点「保存资料」原来会真的发一次写请求，并提示「资料已保存至我的收藏」。
   用户没改任何东西却被告知保存成功，误以为刚才的输入已经生效。
   新建资料不走这条判断：那时「没有改动」只是还没填，拦下来反而挡住正常的填写提示。 */
export function savedResourceSaveHint(original: string, draft: unknown, fileSelected: boolean, isNew: boolean): string {
  if (isNew || fileSelected) return "";
  return JSON.stringify(draft) === original ? "还没有改动，改完再保存。" : "";
}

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
function resourceSource(value: unknown): SavedResourceSource | undefined {
  return value === "manual" || value === "discover" || value === "report" ? value : undefined;
}

export function parseSavedResource(value: unknown): SavedResource {
  const d = object(value);
  if (!string(d.id, 36) || !UUID.test(d.id) || !integer(d.revision, 1, 100000) ||
      !string(d.title, 160) || !d.title.trim() || !string(d.category, 48) || !string(d.note, 12000) ||
      !(d.url === null || string(d.url, 2048) && safeResourceUrl(d.url)) ||
      (d.url === null && !d.note.trim() && d.file_name === null) ||
      !Array.isArray(d.tags) || d.tags.length > 8 || d.tags.some((tag) => !string(tag, 32) || !tag.trim()) ||
      ![d.source_id, d.source_version_id].every((id) => id === null || string(id, 36) && UUID.test(id)) ||
      (d.source_id === null) !== (d.source_version_id === null) ||
      !(d.file_name === null || string(d.file_name, 160) && d.file_name.length > 0) ||
      !(d.file_content_type === null || ["application/pdf", "text/plain", "text/markdown"].includes(d.file_content_type as string)) ||
      !(d.file_size === null || integer(d.file_size, 1, 2 * 1024 * 1024)) ||
      !(d.file_sha256 === null || typeof d.file_sha256 === "string" && /^[0-9a-f]{64}$/.test(d.file_sha256)) ||
      !(d.file_deleted_at === null || typeof d.file_deleted_at === "string" && Number.isFinite(Date.parse(d.file_deleted_at))) ||
      typeof d.file_available !== "boolean" ||
      ((d.file_name === null) !== (d.file_size === null) || (d.file_name === null) !== (d.file_sha256 === null) ||
       (d.file_name === null) !== (d.file_content_type === null) ||
       d.file_available !== (d.file_name !== null && d.file_deleted_at === null)) ||
      ![d.created_at, d.updated_at].every((date) => typeof date === "string" && Number.isFinite(Date.parse(date)))) {
    throw new Error("收藏数据格式无法识别");
  }
  const source = resourceSource(d.source);
  return { id: d.id, revision: d.revision, title: d.title, url: d.url as string | null,
    category: d.category, note: d.note, tags: d.tags as string[], source_id: d.source_id as string | null,
    source_version_id: d.source_version_id as string | null, file_name: d.file_name as string | null,
    file_content_type: d.file_content_type as string | null, file_size: d.file_size as number | null,
    file_sha256: d.file_sha256 as string | null, file_deleted_at: d.file_deleted_at as string | null,
    file_available: d.file_available as boolean, created_at: d.created_at as string, updated_at: d.updated_at as string,
    ...(source ? { source } : {}) };
}

async function request(path: string, init?: RequestInit): Promise<Response> {
  const response = await readFetch(ORIGIN + path, { cache: "no-store", credentials: API_CREDENTIALS, ...init });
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
  const limit = filters.limit ?? 25;
  if (!Number.isSafeInteger(limit) || limit < 1 || limit > 100) throw new Error("收藏分页大小无效");
  const params = new URLSearchParams({ limit: String(limit), offset: String(filters.offset ?? 0) });
  if (filters.query?.trim()) params.set("q", filters.query.trim());
  if (filters.category !== undefined) params.set("category", filters.category);
  if (filters.kind) params.set("kind", filters.kind);
  if (filters.source) params.set("source", filters.source);
  if (filters.tag?.trim()) params.set("tag", filters.tag.trim());
  if (filters.sort) params.set("sort", filters.sort);
  const data = object(await (await request("/v1/saved-resources?" + params)).json());
  if (!Array.isArray(data.items) || !integer(data.total, 0, Number.MAX_SAFE_INTEGER) ||
      !integer(data.limit, 1, 100) || !integer(data.offset, 0, 10000) || data.items.length > data.limit ||
      data.items.length > data.total || !Array.isArray(data.categories)) throw new Error("收藏列表格式无法识别");
  const categories = data.categories.map((value) => {
    const item = object(value);
    if (!string(item.name, 48) || !integer(item.count, 1, Number.MAX_SAFE_INTEGER)) throw new Error("收藏分类格式无法识别");
    return { name: item.name, count: item.count };
  });
  return { items: data.items.map(parseSavedResource), total: data.total, limit: data.limit, offset: data.offset, categories };
}
export async function fetchSavedResource(id: string): Promise<SavedResource> {
  if (!UUID.test(id)) throw new Error("收藏编号无效");
  const data = parseSavedResource(await (await request("/v1/saved-resources/" + id)).json());
  if (data.id !== id) throw new Error("收藏数据格式无法识别");
  return data;
}
export async function saveResource(id: string, input: SaveResourceInput): Promise<SavedResource> {
  if (!UUID.test(id)) throw new Error("收藏编号无效");
  const saved = parseSavedResource(await (await request("/v1/saved-resources/" + id, {
    method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify(input),
  })).json());
  if (saved.id !== id || saved.revision !== input.expected_revision + 1) throw new Error("收藏版本不一致");
  return saved;
}

export function resourceEdit(row: SavedResource, title: string, note: string, url: string): SaveResourceInput {
  return {
    expected_revision: row.revision, title: title.trim(), note: note.trim(),
    url: row.source_version_id ? row.url : url.trim() || null,
    category: row.category, tags: row.tags, source_id: row.source_id, source_version_id: row.source_version_id,
    ...(row.source ? { origin: row.source } : {}),
  };
}
function savedFileFormat(file: File): "pdf" | "txt" | "md" {
  const extension = file.name.split(".").at(-1)?.toLowerCase();
  if (extension !== "pdf" && extension !== "txt" && extension !== "md") throw new Error("请选择 PDF、TXT 或 Markdown 文件。");
  if (!file.size || file.size > 2 * 1024 * 1024) throw new Error("文件需在 1 字节至 2 MB 之间。");
  return extension;
}
async function savedFileBody(file: File) {
  const file_format = savedFileFormat(file);
  const bytes = new Uint8Array(await file.arrayBuffer());
  let binary = "";
  for (let offset = 0; offset < bytes.length; offset += 8192) {
    binary += String.fromCharCode(...bytes.subarray(offset, offset + 8192));
  }
  return { file_format, file_name: file.name, content_base64: btoa(binary) };
}
export async function previewSavedResourceFile(id: string, file: File): Promise<SavedFilePreview> {
  if (!UUID.test(id)) throw new Error("收藏编号无效");
  const response = await request("/v1/saved-resources/" + id + "/file-preview", {
    method: "POST", body: JSON.stringify(await savedFileBody(file)),
    headers: { "Content-Type": "application/json" },
    signal: AbortSignal.timeout(25000),
  });
  const row = object(await response.json());
  if (row.schema_version !== "saved-resource-file-preview-v1" || row.file_name !== file.name ||
      row.file_size !== file.size || typeof row.file_sha256 !== "string" ||
      !/^[0-9a-f]{64}$/.test(row.file_sha256) || typeof row.preview_text !== "string" ||
      row.preview_text.length > 4000 || typeof row.preview_truncated !== "boolean") {
    throw new Error("文件预览结果无法识别");
  }
  return row as SavedFilePreview;
}
export async function uploadSavedResourceFile(
  id: string,
  file: File,
  preview: SavedFilePreview,
  input: Omit<SaveResourceInput, "url" | "source_id" | "source_version_id">,
): Promise<SavedResource> {
  if (!UUID.test(id) || preview.file_size !== file.size || preview.file_name !== file.name) {
    throw new Error("文件预览已失效，请重新选择并预览。");
  }
  const { expected_revision, title, category, note, tags } = input;
  const response = await request("/v1/saved-resources/" + id + "/file", {
    method: "PUT", headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ ...await savedFileBody(file), expected_revision, title, category, note, tags,
      expected_sha256: preview.file_sha256 }),
    signal: AbortSignal.timeout(25000),
  });
  return parseSavedResource(await response.json());
}
export async function deleteSavedResourceFile(id: string, revision: number): Promise<void> {
  if (!UUID.test(id) || !integer(revision, 1, 100000)) throw new Error("文件版本无效");
  await request("/v1/saved-resources/" + id + "/file?revision=" + revision, { method: "DELETE" });
}
export async function downloadSavedResourceFile(id: string, signal?: AbortSignal): Promise<{ blob: Blob; fileName: string; sha256: string }> {
  if (!UUID.test(id)) throw new Error("收藏编号无效");
  const response = await request("/v1/saved-resources/" + id + "/file", { signal });
  const disposition = response.headers.get("content-disposition") ?? "";
  const match = /filename\*=UTF-8''([^;]+)/i.exec(disposition);
  const fileName = match ? decodeURIComponent(match[1]!) : "资料";
  const sha256 = response.headers.get("x-file-sha256") ?? "";
  if (!/^[0-9a-f]{64}$/.test(sha256)) throw new Error("下载文件校验信息无法识别");
  const blob = await response.blob();
  const digest = await crypto.subtle.digest("SHA-256", await blob.arrayBuffer());
  const actual = [...new Uint8Array(digest)].map((byte) => byte.toString(16).padStart(2, "0")).join("");
  if (actual !== sha256) throw new Error("下载文件校验失败，请稍后重试。");
  if (!fileName || fileName.length > 160 || /[\\/\u0000-\u001f\u007f]/.test(fileName)) {
    throw new Error("下载文件名无法识别");
  }
  return { blob, fileName, sha256 };
}
export async function removeResource(id: string, revision: number): Promise<void> {
  if (!UUID.test(id) || !integer(revision, 1, 100000)) throw new Error("收藏版本无效");
  await request("/v1/saved-resources/" + id + "?revision=" + revision, { method: "DELETE" });
}

export async function createResource(id: string, input: SaveResourceInput, file?: File): Promise<SavedResource> {
  if (!UUID.test(id)) throw new Error("收藏编号无效");
  const attachment = file ? {
    file_name: file.name,
    file_content_type: { pdf: "application/pdf", txt: "text/plain", md: "text/markdown" }[savedFileFormat(file)],
    file_content_base64: (await savedFileBody(file)).content_base64,
  } : {};
  const saved = parseSavedResource(await (await request("/v1/saved-resources", {
    method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ ...input, resource_id: id, ...attachment }),
    signal: file ? AbortSignal.timeout(25000) : undefined,
  })).json());
  if (saved.id !== id || saved.revision !== 1) throw new Error("收藏版本不一致");
  return saved;
}

export async function removeResources(items: Array<{ id: string; revision: number; delete_file?: boolean }>): Promise<number> {
  if (!items.length || items.length > 100 ||
      new Set(items.map((item) => item.id)).size !== items.length ||
      !items.every((item) => UUID.test(item.id) && integer(item.revision, 1, 100000))) {
    throw new Error("收藏删除参数无效");
  }
  const response = await request("/v1/saved-resources/batch-delete", {
    method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ items: items.map(({ id, revision, delete_file }) => ({ id, revision, delete_file: delete_file === true })) }),
  });
  const data = object(await response.json());
  if (data.removed !== items.length) throw new Error("收藏删除结果无法识别");
  return items.length;
}

export function resourceErrorMessage(cause: unknown): string {
  if (cause instanceof ResourceApiError) {
    if (cause.code === "SAVED_RESOURCE_DUPLICATE_URL") return "这个链接已在收藏中，请搜索后编辑已有资料。";
    if (cause.code === "SAVED_RESOURCE_FILE_ALREADY_ATTACHED") return "这项收藏已有文件。请先单独删除文件，再添加替换文件。";
    if (cause.code === "SAVED_RESOURCE_CONTENT_REQUIRED") return "请为资料填写链接、笔记内容，或先上传文件。";
    if (cause.code === "SAVED_RESOURCE_FILE_TARGET_INVALID") return "文件会作为单独资料保存，不能覆盖已有链接或笔记。";
    if (cause.code === "SAVED_RESOURCE_FILE_MUST_BE_DELETED_FIRST") return "请先单独删除附件，再移除收藏。";
    if (cause.code === "SAVED_RESOURCE_FILE_INVALID") return "文件无法识别。请检查格式、文件名和 2 MB 大小限制。";
    if (cause.code === "SAVED_RESOURCE_FILE_PREVIEW_STALE") return "预览后的文件内容已变化，请重新预览再保存。";
    if (cause.status === 409) return "这份资料已在其他位置更新。你的输入已保留，请先查看最新版本再编辑。";
    if (cause.status === 404) return "这份资料已被移除，或当前服务尚未启用收藏功能。";
    if (cause.status === 422) return "资料未能保存，请检查标题、链接及内容长度。";
  }
  if (cause instanceof Error && /^(请选择 PDF|文件需在|收藏版本不一致)/.test(cause.message)) return cause.message;
  return "暂时无法连接收藏服务。你的输入已保留，请检查连接后重试。";
}
