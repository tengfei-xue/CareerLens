import { API_CREDENTIALS, API_ORIGIN as ORIGIN } from "./api-credentials.ts";
import type { ProfileFact } from "./research-api.ts";
import { readFetch } from "./read-retry.ts";

const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[1-8][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/i;
const PROVENANCE_KINDS = [
  "user_entered",
  "profile_target",
  "profile_work",
  "profile_project",
  "profile_learning",
  "task_answer",
] as const;
type MemoryProvenanceKind = (typeof PROVENANCE_KINDS)[number];

export type MemoryFact = ProfileFact & {
  id: string;
  revision: number;
  status: "active" | "invalidated";
  provenance_kind: MemoryProvenanceKind;
  confirmed_at: string;
  created_at: string;
  updated_at: string;
  expires_at: string | null;
  last_used_at: string | null;
  last_used_task_id: string | null;
};
export type MemoryContent = ProfileFact & { confirmed: true; expires_at: string | null };
export type MemoryReference = { id: string; revision: number };
const SUGGESTION_SOURCES = ["profile_target", "profile_work", "profile_project", "profile_learning"] as const;
export type MemorySuggestion = { id: string; statement: string } & (
  { source: (typeof SUGGESTION_SOURCES)[number] } | { source: "task_answer"; task_id: string }
);
export type MemorySuggestions = { profile_revision: number; suggestions: MemorySuggestion[] };
export type MemoryReuse = { enabled: boolean; revision: number };

const LEARNING_PREFIX = /^学习经历[：:]\s*/;
const DEGREE = /(?:本科|专科|大专|硕士|博士|研究生|学士|高中|中专)/g;
const YEAR = /(?:19|20)\d{2}(?:[./年-]\d{1,2}(?:月)?)?/g;

export function memoryStatement(item: Pick<MemoryFact, "statement" | "provenance_kind">): string {
  if (item.provenance_kind !== "profile_learning") return item.statement;
  const text = item.statement.replace(LEARNING_PREFIX, "");
  const [head, ...rest] = text.split("。");
  if (!rest.length) return text;
  const match = /^(.+?)(?:（(.+)）)?$/.exec(head);
  const title = match?.[1] ?? head;
  const organization = match?.[2] ?? "";
  const [first, ...tail] = rest;
  let remainder = first;
  if (organization) remainder = remainder.split(organization).join("");
  for (const part of title.replace(DEGREE, "").split(/\s+/)) {
    if (part) remainder = remainder.split(part).join("");
  }
  remainder = remainder.replace(DEGREE, "").replace(YEAR, "").replace(/[\s\-–—|｜·:：,，./]+/g, "");
  if (remainder) return text;
  const kept = tail.join("。").trim();
  return kept ? `${head}。${kept}` : head;
}

/* 编辑已有经历时，勾上确认框、不改任何内容就点「保存修改」，原来会真的发一次写请求
   并提示「已保存」。用户没改任何东西却被告知保存成功。
   新增经历不走这条判断：那时「没有改动」只是还没填。 */
export function memoryDraftSaveHint(
  original: Pick<MemoryFact, "statement" | "excerpt" | "evidence_status"> | null,
  draft: Pick<MemoryFact, "statement" | "excerpt" | "evidence_status">,
): string {
  if (!original) return "";
  const same = original.statement.trim() === draft.statement.trim()
    && (original.excerpt ?? "").trim() === (draft.excerpt ?? "").trim()
    && original.evidence_status === draft.evidence_status;
  return same ? "还没有改动，改完再保存。" : "";
}

export function memoryState(fact: Pick<MemoryFact, "status" | "expires_at">, now = Date.now()) {
  if (fact.status === "invalidated") return "已失效";
  if (fact.expires_at && Date.parse(fact.expires_at) <= now) return "已过期";
  return "有效";
}

export function memoryContentError(content: MemoryContent, now = Date.now()): string {
  if (!content.statement.trim() || [...content.statement].length > 500) return "请填写 1–500 字的经历。";
  if (content.excerpt !== null && (!content.excerpt.includes(content.statement) || [...content.excerpt].length > 1000)) {
    return "原文片段须包含完整经历，最多 1000 字。";
  }
  if (content.expires_at && !(Date.parse(content.expires_at) > now)) return "请选择将来的有效期，或清空日期。";
  return "";
}

export class MemoryApiError extends Error {
  readonly status: number;
  constructor(status: number, code?: string) {
    super(code === "MEMORY_DUPLICATE_OR_CONFLICT" ? "已有相同经历，请在列表中查看或修改。" :
      code === "MEMORY_REUSE_DISABLED" ? "请先在我的经历中开启复用。" :
      status === 409 ? "资料已变化，请刷新后重新操作。" :
      status === 422 ? "请检查经历内容、原文片段和确认选项。" :
        "经历与建议暂不可用。你仍可以在个人背景中补充经历。");
    this.status = status;
  }
}

function object(value: unknown): Record<string, unknown> {
  if (!value || typeof value !== "object" || Array.isArray(value)) throw new Error("Invalid Memory response");
  return value as Record<string, unknown>;
}
function timestamp(value: unknown): value is string {
  return typeof value === "string" && Number.isFinite(Date.parse(value));
}
function revision(value: unknown): value is number {
  return Number.isSafeInteger(value) && (value as number) >= 1;
}
function provenanceKind(value: unknown): value is MemoryProvenanceKind {
  return typeof value === "string" && PROVENANCE_KINDS.some((kind) => kind === value);
}
function profile(value: unknown): ProfileFact {
  const row = object(value);
  if (typeof row.statement !== "string" || !row.statement.trim() || [...row.statement].length > 500 ||
      !(row.excerpt === null || (typeof row.excerpt === "string" && [...row.excerpt].length <= 1000 && row.excerpt.includes(row.statement))) ||
      !(row.evidence_status === "self_reported" || row.evidence_status === "insufficient")) {
    throw new Error("Invalid Memory response");
  }
  return { statement: row.statement, excerpt: row.excerpt, evidence_status: row.evidence_status };
}
function fact(value: unknown): MemoryFact {
  const row = object(value);
  const content = profile(row);
  const provenance = provenanceKind(row.provenance_kind) ? row.provenance_kind : null;
  // Mutation receipts omit list-only usage metadata.
  const hasUsageFields = row.last_used_at !== undefined || row.last_used_task_id !== undefined;
  const lastUsedAt = hasUsageFields ? row.last_used_at : null;
  const lastUsedTaskId = hasUsageFields ? row.last_used_task_id : null;
  if (typeof row.id !== "string" || !UUID.test(row.id) || !revision(row.revision) ||
      !(row.status === "active" || row.status === "invalidated") || provenance === null ||
      !timestamp(row.confirmed_at) || !timestamp(row.created_at) || !timestamp(row.updated_at) ||
      !(row.expires_at === null || timestamp(row.expires_at)) ||
      !(lastUsedAt === null || timestamp(lastUsedAt)) ||
      !(lastUsedTaskId === null || typeof lastUsedTaskId === "string" && UUID.test(lastUsedTaskId)) ||
      (lastUsedAt === null) !== (lastUsedTaskId === null)) throw new Error("Invalid Memory response");
  return { ...content, id: row.id, revision: row.revision, status: row.status, provenance_kind: provenance,
    confirmed_at: row.confirmed_at, created_at: row.created_at, updated_at: row.updated_at, expires_at: row.expires_at,
    last_used_at: lastUsedAt, last_used_task_id: lastUsedTaskId };
}
async function send(path: string, body?: unknown, resource = "/facts", method = "POST"): Promise<Response> {
  const response = await readFetch(ORIGIN + "/v1/memory" + resource + path, {
    cache: "no-store", credentials: API_CREDENTIALS,
    ...(body === undefined ? {} : { method, headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) }),
  });
  if (!response.ok) {
    const body = await response.json().catch(() => null);
    throw new MemoryApiError(response.status, body?.error?.code);
  }
  return response;
}
async function request(path: string, body?: unknown, resource = "/facts"): Promise<unknown> {
  return (await send(path, body, resource)).json();
}
function reusePreference(value: unknown): MemoryReuse {
  const row = object(value);
  const version = row.revision;
  if (typeof row.enabled !== "boolean" || !(version === 0 || revision(version)) ||
      version > 100001 || (version === 0 && row.enabled)) throw new Error("Invalid Memory response");
  return { enabled: row.enabled, revision: version };
}
export async function fetchMemoryReuse(): Promise<MemoryReuse> {
  return reusePreference(await request("", undefined, "/reuse"));
}
export async function saveMemoryReuse(enabled: boolean, expectedRevision: number): Promise<MemoryReuse> {
  const response = await send("", { enabled, expected_revision: expectedRevision }, "/reuse", "PUT");
  const result = reusePreference(await response.json());
  if (result.enabled !== enabled ||
      (result.revision !== expectedRevision && result.revision !== expectedRevision + 1)) {
    throw new Error("Invalid Memory response");
  }
  return result;
}
export async function fetchMemorySuggestions(includeTaskAnswers = false): Promise<MemorySuggestions> {
  const row = object(await request(includeTaskAnswers ? "?include_task_answers=true" : "", undefined, "/suggestions"));
  const version = row.profile_revision;
  if (!(version === 0 || revision(version)) || !Array.isArray(row.suggestions) ||
      row.suggestions.length > 8) {
    throw new Error("Invalid Memory response");
  }
  const ids = new Set<string>();
  const suggestions = row.suggestions.map((value: unknown): MemorySuggestion => {
    const item = object(value);
    if (typeof item.id !== "string" || !UUID.test(item.id) || ids.has(item.id) ||
        typeof item.statement !== "string" || !item.statement.trim() || [...item.statement].length > 500) {
      throw new Error("Invalid Memory response");
    }
    ids.add(item.id);
    if (item.source === "task_answer") {
      if (!includeTaskAnswers || typeof item.task_id !== "string" || !UUID.test(item.task_id)) {
        throw new Error("Invalid Memory response");
      }
      return { id: item.id, statement: item.statement, source: item.source, task_id: item.task_id };
    }
    const source = SUGGESTION_SOURCES.find((candidate) => candidate === item.source);
    if (!source || version === 0) throw new Error("Invalid Memory response");
    return { id: item.id, statement: item.statement, source };
  });
  return { profile_revision: version, suggestions };
}
function checkSuggestion(candidate: MemorySuggestion, version: number) {
  if (!UUID.test(candidate.id) || !(revision(version) || (version === 0 && candidate.source === "task_answer"))) {
    throw new Error("Invalid Memory suggestion");
  }
}
export async function acceptMemorySuggestion(candidate: MemorySuggestion, version: number): Promise<MemoryFact> {
  checkSuggestion(candidate, version);
  const result = fact(await request("/" + candidate.id + "/acceptance", { profile_revision: version }, "/suggestions"));
  if (result.id !== candidate.id || result.statement !== candidate.statement || result.status !== "active" ||
      result.revision !== 1 || result.evidence_status !== "self_reported" || result.excerpt !== null ||
      result.expires_at !== null) throw new Error("Invalid Memory response");
  return result;
}
export async function dismissMemorySuggestion(candidate: MemorySuggestion, version: number): Promise<void> {
  checkSuggestion(candidate, version);
  const response = await send("/" + candidate.id + "/dismissal", { profile_revision: version }, "/suggestions");
  if (response.status !== 204) throw new Error("Invalid Memory response");
}
export async function fetchMemory(page = 0): Promise<{ facts: MemoryFact[]; page: number }> {
  const row = object(await request("?page=" + page));
  if (!Array.isArray(row.facts) || row.facts.length > 20 || row.page !== page) throw new Error("Invalid Memory response");
  return { facts: row.facts.map(fact), page };
}
function memoryReceipt(value: unknown, id: string, revision: number, content?: MemoryContent): MemoryFact {
  const saved = fact(value);
  if (saved.id !== id || saved.revision !== revision || saved.status !== (content ? "active" : "invalidated")) {
    throw new Error("Invalid Memory response");
  }
  if (content && (saved.statement !== content.statement.trim() || saved.excerpt !== (content.excerpt?.trim() ?? null) ||
      saved.evidence_status !== content.evidence_status || (saved.expires_at === null) !== (content.expires_at === null) ||
      (saved.expires_at && content.expires_at && Date.parse(saved.expires_at) !== Date.parse(content.expires_at)))) {
    throw new Error("Invalid Memory response");
  }
  return saved;
}

export async function saveMemory(id: string, content: MemoryContent): Promise<MemoryFact> {
  return memoryReceipt(await request("", { id, ...content }), id, 1, content);
}
export async function correctMemory(reference: MemoryReference, content: MemoryContent): Promise<MemoryFact> {
  const result = await request("/" + encodeURIComponent(reference.id) + "/correction", { expected_revision: reference.revision, ...content });
  return memoryReceipt(result, reference.id, reference.revision + 1, content);
}
export async function invalidateMemory(reference: MemoryReference): Promise<MemoryFact> {
  const result = await request("/" + encodeURIComponent(reference.id) + "/invalidation", { expected_revision: reference.revision });
  return memoryReceipt(result, reference.id, reference.revision + 1);
}
export async function deleteMemory(reference: MemoryReference): Promise<void> {
  const row = object(await request("/" + encodeURIComponent(reference.id) + "/deletion", { expected_revision: reference.revision }));
  if (row.id !== reference.id || row.revision !== reference.revision + 1 || row.status !== "deleted" ||
      Object.keys(row).some((key) => !["id", "revision", "status"].includes(key))) throw new Error("Invalid Memory response");
}
export async function selectMemory(references: MemoryReference[]): Promise<ProfileFact[]> {
  if (references.length < 1 || references.length > 5 || new Set(references.map((ref) => ref.id)).size !== references.length) {
    throw new Error("请选择 1–5 条不同的经历。");
  }
  const row = object(await request("/selection", { facts: references }));
  if (!Array.isArray(row.profile) || row.profile.length !== references.length) throw new Error("Invalid Memory response");
  const copied = row.profile.map(profile);
  if (copied.reduce((sum, item) => sum + [...item.statement].length, 0) > 2000 ||
      copied.reduce((sum, item) => sum + [...item.statement].length + [...(item.excerpt ?? "")].length, 0) > 6000) throw new Error("Invalid Memory response");
  return copied;
}
