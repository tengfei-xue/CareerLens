import { API_CREDENTIALS, API_ORIGIN as ORIGIN } from "./api-credentials.ts";
import { parseSavedResource, type SavedResource } from "./saved-resources-api.ts";
import { sessionFetch } from "./session-fetch.ts";
const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;
const REPOSITORY_URL = /^https:\/\/github\.com\/[A-Za-z0-9-]{1,100}\/[A-Za-z0-9_.-]{1,100}$/;
const REPOSITORY = /^[A-Za-z0-9-]{1,100}\/[A-Za-z0-9_.-]{1,100}$/;
const REVIEWED_SNAPSHOT_URL = /^https:\/\/github\.com\/[A-Za-z0-9-]{1,100}\/[A-Za-z0-9_.-]{1,100}\/blob\/[0-9a-f]{40}\/README\.md$/i;
export type LearningTopicReason = { background_status: "mentioned" | "not_mentioned" };
export type LearningContext = {
  provider: "github-public-repositories";
  role_id: string;
  role_revision: number;
  profile_revision: number;
  topics: string[];
  recent_results: LearningResults[];
  topic_reasons?: Record<string, LearningTopicReason>;
};
export type LearningResource = { title: string; url: string; description: string; language: string | null; updated_at: string; saved: boolean; saved_resource_id?: string; source_version_id?: string | null };
export type LearningPreview = { markdown: string; sourceUrl: string; contentKind: "original_readme" };
export type LearningPagination = { page: number; page_size: number; total: number; total_pages: number };
export type LearningResults = Omit<LearningContext, "topics" | "topic_reasons" | "recent_results"> & {
  topic: string; checked_at: string; incomplete: boolean; items: LearningResource[]; pagination?: LearningPagination;
};
export type ReviewedLearningSnapshot = { url: string; source_version_id: string | null };
export type AutomaticLearningStatus = "disabled" | "waiting" | "ready" | "unavailable";
export type AutomaticLearningResponse = {
  status: AutomaticLearningStatus;
  result: LearningResults | null;
  new_count: number;
};
export class LearningApiError extends Error {
  readonly status: number;
  readonly code: string | null;
  constructor(status: number, code: string | null = null) { super("资料检索失败"); this.status = status; this.code = code; }
}
function object(value: unknown): Record<string, unknown> {
  if (!value || typeof value !== "object" || Array.isArray(value)) throw new Error("资料格式无法识别");
  return value as Record<string, unknown>;
}
function base(value: unknown, roleId: string) {
  const row = object(value);
  if (row.provider !== "github-public-repositories" || row.role_id !== roleId ||
      !Number.isSafeInteger(row.role_revision) || (row.role_revision as number) < 1 ||
      !Number.isSafeInteger(row.profile_revision) || (row.profile_revision as number) < 1) throw new Error("资料上下文已失效");
  return row;
}
function text(value: unknown, max: number): value is string { return typeof value === "string" && value.length <= max; }
function learningUrl(value: unknown): value is string {
  return typeof value === "string" && REPOSITORY_URL.test(value) && !value.endsWith("/.") && !value.endsWith("/..");
}
function topicReasons(value: unknown, topics: string[]): Record<string, LearningTopicReason> {
  const row = object(value);
  const allowedTopics = new Set(topics);
  if (Object.keys(row).some((topic) => !allowedTopics.has(topic))) throw new Error("学习方向说明无法识别");
  return Object.fromEntries(Object.entries(row).map(([topic, value]) => {
    const reason = object(value);
    const status = reason.background_status;
    if (Object.keys(reason).length !== 1 || (status !== "mentioned" && status !== "not_mentioned")) {
      throw new Error("学习方向说明无法识别");
    }
    return [topic, { background_status: status }];
  }));
}
async function request(path: string, signal: AbortSignal | undefined, body?: object, method?: "POST"): Promise<unknown> {
  const response = await sessionFetch(ORIGIN + path, {
    cache: "no-store", credentials: API_CREDENTIALS, signal: signal ? AbortSignal.any([signal, AbortSignal.timeout(25000)]) : AbortSignal.timeout(25000),
    ...(method || body ? { method: method ?? "POST", ...(body ? { headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) } : {}) } : {}),
  });
  if (!response.ok) {
    const body = await response.json().catch(() => null);
    const code = typeof body?.error?.code === "string" ? body.error.code : null;
    throw new LearningApiError(response.status, code);
  }
  return response.json();
}
export async function fetchLearningContext(roleId: string, signal?: AbortSignal): Promise<LearningContext> {
  if (!UUID.test(roleId)) throw new Error("岗位编号无效");
  const row = base(await request("/v1/learning-resources/context/" + roleId, signal), roleId);
  if (!Array.isArray(row.topics) || row.topics.length > 6 || row.topics.some((topic) => !text(topic, 32) || !topic.trim()) ||
      new Set(row.topics).size !== row.topics.length) throw new Error("学习方向无法识别");
  const context: LearningContext = {
    provider: "github-public-repositories",
    role_id: roleId,
    role_revision: row.role_revision as number,
    profile_revision: row.profile_revision as number,
    topics: row.topics as string[],
    recent_results: [],
  };
  if (row.topic_reasons !== undefined) context.topic_reasons = topicReasons(row.topic_reasons, context.topics);
  const recentResults = row.recent_results ?? [];
  if (!Array.isArray(recentResults) || recentResults.length > context.topics.length) {
    throw new Error("最近的资料结果无法识别");
  }
  context.recent_results = recentResults.map((value) => {
    const result = parseResults(value, roleId);
    if (result.role_revision !== context.role_revision || result.profile_revision !== context.profile_revision ||
        !context.topics.includes(result.topic)) throw new Error("最近的资料结果已失效");
    return result;
  });
  return context;
}

function paginationOf(row: Record<string, unknown>): LearningPagination | undefined {
  const { page, page_size, total, total_pages } = row;
  if (![page, page_size, total, total_pages].every((value) => Number.isSafeInteger(value))) return undefined;
  if ((page as number) < 1 || (page_size as number) < 1 || (total as number) < 0 || (total_pages as number) < 1) return undefined;
  return { page: page as number, page_size: page_size as number, total: total as number, total_pages: total_pages as number };
}

function parseResults(value: unknown, roleId: string): LearningResults {
  const row = base(value, roleId);
  if (!text(row.topic, 32) || !row.topic.trim() || !text(row.checked_at, 40) || !Number.isFinite(Date.parse(row.checked_at)) ||
      typeof row.incomplete !== "boolean" || !Array.isArray(row.items) || row.items.length > 8) throw new Error("检索结果无法识别");
  const items = row.items.map((value): LearningResource => {
    const item = object(value);
    if (!text(item.title, 201) || !REPOSITORY.test(item.title) ||
        [".", ".."].includes(item.title.split("/")[1]!) || item.url !== "https://github.com/" + item.title ||
        !text(item.description, 600) || !(item.language === null || text(item.language, 80)) ||
        !text(item.updated_at, 40) || !Number.isFinite(Date.parse(item.updated_at)) ||
        typeof item.saved !== "boolean") throw new Error("资料链接或内容无法识别");
    const result: LearningResource = { title: item.title, url: item.url as string, description: item.description,
      language: item.language as string | null, updated_at: item.updated_at, saved: item.saved };
    if (item.saved_resource_id !== undefined || item.source_version_id !== undefined) {
      if (!item.saved || typeof item.saved_resource_id !== "string" || !UUID.test(item.saved_resource_id) ||
          !(item.source_version_id === null || typeof item.source_version_id === "string" && UUID.test(item.source_version_id))) {
        throw new Error("收藏与资料版本不一致");
      }
      result.saved_resource_id = item.saved_resource_id;
      result.source_version_id = item.source_version_id;
    }
    return result;
  });
  if (new Set(items.map((item) => item.url.toLowerCase())).size !== items.length) throw new Error("资料结果重复");
  const pagination = paginationOf(row);
  return { provider: "github-public-repositories", role_id: roleId, role_revision: row.role_revision as number, profile_revision: row.profile_revision as number,
    topic: row.topic, checked_at: row.checked_at, incomplete: row.incomplete, items, ...(pagination ? { pagination } : {}) };
}

/* 页码与每页数量都由服务端处理；不传 page 时沿用接口默认首页。 */
export async function discoverLearningResources(roleId: string, topic: string, signal?: AbortSignal, page?: number): Promise<LearningResults> {
  if (!UUID.test(roleId) || !text(topic, 32) || !topic.trim()) throw new Error("学习方向无效");
  const row = base(await request("/v1/learning-resources/discover", signal, {
    role_id: roleId, topic, ...(Number.isSafeInteger(page) && (page as number) >= 1 ? { page } : {}),
  }), roleId);
  if (row.topic !== topic) throw new Error("检索结果无法识别");
  return parseResults(row, roleId);
}

export async function fetchLearningPreview(roleId: string, topic: string, repository: string, signal: AbortSignal): Promise<LearningPreview> {
  if (!UUID.test(roleId) || !text(topic, 32) || !topic.trim() ||
      !REPOSITORY.test(repository) || [".", ".."].includes(repository.split("/")[1]!)) {
    throw new Error("资料预览参数无效");
  }
  const row = object(await request("/v1/learning-resources/preview", signal, { role_id: roleId, topic, repository }));
  const source = typeof row.source_url === "string" ? URL.parse(row.source_url) : null;
  if (row.repository !== repository || row.content_kind !== "original_readme" || !text(row.markdown, 128_000) || !row.markdown.trim() ||
      typeof row.blob_sha !== "string" || !/^[a-f0-9]{40}$/.test(row.blob_sha) ||
      !source || source.origin !== "https://github.com" || source.username || source.password ||
      source.search || source.hash || !source.pathname.toLowerCase().startsWith(`/${repository.toLowerCase()}/blob/`)) {
    throw new Error("README 格式无法识别");
  }
  return { markdown: row.markdown, sourceUrl: source.href, contentKind: "original_readme" };
}

export async function refreshLearningResources(
  signal?: AbortSignal,
  page = 1,
  roleId?: string,
  topic?: string,
): Promise<AutomaticLearningResponse> {
  if (!Number.isSafeInteger(page) || page < 1) throw new Error("资料页码无效");
  if (roleId !== undefined && !UUID.test(roleId)) throw new Error("岗位编号无效");
  if (topic !== undefined && (!text(topic, 32) || !topic.trim())) throw new Error("学习方向无效");
  const selected = (roleId ? `&role_id=${encodeURIComponent(roleId)}` : "") +
    (topic ? `&topic=${encodeURIComponent(topic)}` : "");
  const response = parseAutomatic(await request(
    `/v1/learning-resources/refresh?page=${page}&page_size=8${selected}`,
    signal,
    undefined,
    "POST",
  ));
  if (response.result && (roleId && response.result.role_id !== roleId || topic && response.result.topic !== topic)) {
    throw new Error("刷新结果与所选岗位或方向不一致");
  }
  return response;
}

export type PublishedLearningResource = { repository: string; source_id: string; source_version_id: string; reused: boolean };

export function canPublishSavedLink(url: string | null): boolean {
  return !!url && learningUrl(url.replace(/\/$/, ""));
}

export async function publishSavedResource(resourceId: string, signal?: AbortSignal): Promise<SavedResource> {
  if (!UUID.test(resourceId)) throw new Error("收藏编号无效");
  const row = parseSavedResource(await request("/v1/saved-resources/" + resourceId + "/publish", signal, undefined, "POST"));
  if (row.id !== resourceId || !row.source_id || !row.source_version_id || !canPublishSavedLink(row.url)) {
    throw new Error("资料引用版本未保存");
  }
  return row;
}

export function publicationError(cause: unknown): string {
  if (cause instanceof LearningApiError) {
    if (cause.code === "LEARNING_README_MISSING") return "仓库缺少可读取的 README.md，已保留链接。";
    if (cause.code === "LEARNING_README_TOO_LARGE") return "README.md 超出大小限制，已保留链接。";
    if (cause.status === 429) return "操作频繁，请稍后再生成引用版本。";
    if (cause.status === 409 || cause.code === "SAVED_RESOURCE_NOT_FOUND") return "收藏已变化，请刷新资料列表。";
  }
  return "暂时无法生成引用版本，请稍后重试。";
}

export async function publishLearningResource(roleId: string, topic: string, repository: string, signal?: AbortSignal): Promise<PublishedLearningResource> {
  if (!UUID.test(roleId) || !text(topic, 32) || !topic.trim() ||
      !REPOSITORY.test(repository) || [".", ".."].includes(repository.split("/")[1]!)) {
    throw new Error("资料发布参数无效");
  }
  const row = object(await request("/v1/learning-resources/publish", signal, { role_id: roleId, topic, repository }));
  if (row.repository !== repository ||
      !(typeof row.source_id === "string" && UUID.test(row.source_id)) ||
      !(typeof row.source_version_id === "string" && UUID.test(row.source_version_id)) ||
      typeof row.reused !== "boolean") {
    throw new Error("资料发布结果无法识别");
  }
  return { repository, source_id: row.source_id, source_version_id: row.source_version_id, reused: row.reused };
}

function parseReviewedSnapshot(value: unknown): ReviewedLearningSnapshot | null {
  if (value === null) return null;
  const row = object(value);
  if (Object.keys(row).length !== 2 || typeof row.url !== "string" || !REVIEWED_SNAPSHOT_URL.test(row.url) ||
      !(row.source_version_id === null || typeof row.source_version_id === "string" && UUID.test(row.source_version_id))) {
    throw new Error("固定资料快照无法识别");
  }
  return { url: row.url, source_version_id: row.source_version_id as string | null };
}

function reviewedSnapshotPath(roleId: string, topic: string): string {
  if (!UUID.test(roleId) || !text(topic, 32) || !topic.trim()) throw new Error("学习方向无效");
  return "/v1/learning-resources/context/" + roleId + "/snapshot?topic=" + encodeURIComponent(topic);
}

export async function fetchReviewedLearningSnapshot(
  roleId: string, topic: string, signal?: AbortSignal,
): Promise<ReviewedLearningSnapshot | null> {
  return parseReviewedSnapshot(await request(reviewedSnapshotPath(roleId, topic), signal));
}

export async function saveReviewedLearningSnapshot(
  roleId: string, topic: string, signal?: AbortSignal,
): Promise<ReviewedLearningSnapshot> {
  const value = parseReviewedSnapshot(await request(reviewedSnapshotPath(roleId, topic), signal, undefined, "POST"));
  if (!value) throw new Error("固定资料快照未保存");
  return value;
}

export async function setLearningResourceDismissed(url: string, dismissed: boolean, signal?: AbortSignal): Promise<void> {
  if (!learningUrl(url)) throw new Error("资料链接无效");
  const response = await sessionFetch(ORIGIN + "/v1/learning-resources/dismissals", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ url, dismissed }),
    cache: "no-store",
    credentials: API_CREDENTIALS,
    signal: signal ? AbortSignal.any([signal, AbortSignal.timeout(25000)]) : AbortSignal.timeout(25000),
  });
  if (response.status !== 204) throw new LearningApiError(response.status);
}

export async function fetchAutomaticLearningResources(signal?: AbortSignal): Promise<AutomaticLearningResponse> {
  return parseAutomatic(await request("/v1/learning-resources/automatic", signal));
}

function parseAutomatic(value: unknown): AutomaticLearningResponse {
  const row = object(value);
  const status = row.status;
  if (!["disabled", "waiting", "ready", "unavailable"].includes(String(status)) ||
      !Number.isSafeInteger(row.new_count) || (row.new_count as number) < 0 || (row.new_count as number) > 8 ||
      row.result === undefined) {
    throw new Error("自动检查结果无法识别");
  }
  let result: LearningResults | null = null;
  if (row.result !== null) {
    const saved = object(row.result);
    if (typeof saved.role_id !== "string" || !UUID.test(saved.role_id)) throw new Error("自动检查结果无法识别");
    result = parseResults(saved, saved.role_id);
  }
  if ((status === "disabled" || status === "waiting") &&
      (result !== null || row.new_count !== 0) ||
      status === "ready" && result === null) {
    throw new Error("自动检查状态不一致");
  }
  return { status: status as AutomaticLearningStatus, result, new_count: row.new_count as number };
}

export function learningResultsMatchContext(
  result: LearningResults | null,
  context: LearningContext | null,
  topic: string,
): boolean {
  return Boolean(result && context && result.role_id === context.role_id &&
    result.role_revision === context.role_revision &&
    result.profile_revision === context.profile_revision &&
    context.topics.includes(topic) && result.topic === topic);
}

export function latestLearningResults(context: LearningContext, automatic?: LearningResults | null): LearningResults[] {
  const results = new Map(context.recent_results.map((result) => [result.topic, result]));
  if (automatic && learningResultsMatchContext(automatic, context, automatic.topic)) {
    const current = results.get(automatic.topic);
    if (!current || Date.parse(automatic.checked_at) > Date.parse(current.checked_at)) {
      results.set(automatic.topic, automatic);
    }
  }
  return [...results.values()];
}

export function learningErrorMessage(cause: unknown): string {
  if (cause instanceof LearningApiError) {
    if (cause.code === "LEARNING_SEARCH_BUSY") return "正在查找资料，请稍候片刻再刷新。";
    if (cause.status === 429) return "刚刚已查找过资料，请约 10 秒后再试。";
    if (cause.code === "LEARNING_PROFILE_MISSING" || cause.code === "PROFILE_NOT_FOUND") return "请先完善并保存个人背景，再查找资料。";
    if (cause.code === "LEARNING_ROLE_MISSING") return "请先在「目标岗位」添加一个岗位，再查找资料。";
    if (cause.code === "LEARNING_TOPIC_MISSING") return "目标岗位里还没有识别到可检索的技术方向，请补充岗位要求后再查找。";
    if (cause.code === "LEARNING_CONTEXT_MISSING") return "当前岗位暂不具备资料检索条件，请检查个人背景和岗位要求。";
    if (cause.status === 409) return "请先完善并保存个人背景，再查找适合你的资料。";
    if (cause.status === 404) return "目标岗位已归档或不可读取，请重新选择岗位。";
    if (cause.status === 422) return "岗位要求已更新，请重新选择准备方向。";
  }
  return "暂时无法查找公开资料，请检查连接后重试。";
}
