import { validContextPrivacy, type ContextPrivacyPreferences } from "./preferences-api.ts";
import { API_CREDENTIALS, API_ORIGIN } from "./api-credentials.ts";
import type { MemoryReference } from "./memory-api.ts";
import type { ProfileFact } from "./research-api.ts";
import { readFetch } from "./read-retry.ts";

type RoleDiscoveryProvenance = {
  discovery_provider: string;
  provider_job_id: string;
  published_at: string | null;
  fetched_at: string;
  availability: "listed_at_fetch";
};

export function roleDiscoverySourceName(provider: string): string {
  if (provider === "nowcoder") return "牛客";
  if (provider === "jobicy") return "Jobicy";
  if (provider === "zhipin") return "BOSS直聘";
  return provider;
}

export type RoleRecord = Partial<RoleDiscoveryProvenance> & {
  id: string;
  revision: number;
  title: string;
  company: string | null;
  location: string | null;
  source_kind: "manual" | "user_url" | "platform";
  source_url: string | null;
  description: string;
  content_sha256: string;
  created_at: string;
  archived: boolean;
};

export type SaveRoleInput = Omit<RoleRecord, "revision" | "content_sha256" | "created_at" | "archived" | keyof RoleDiscoveryProvenance> & {
  expected_revision: number;
  request_id: string;
  archived?: boolean;
};

export type ParsedRole = { title: string; company: string | null; location: string | null; description: string };

/* 打开编辑抽屉什么都不改就点「保存岗位」，原来会真的发一次写请求并提示「岗位已保存」。
   用户没改任何东西却被告知保存成功，还会把岗位的更新时间改掉。
   新建岗位不走这条判断：那时「没有改动」只是还没填，拦下来反而挡住正常的填写提示。 */
export function roleDraftSaveHint(original: string, draft: unknown, isNew: boolean): string {
  if (isNew) return "";
  return JSON.stringify(draft) === original ? "还没有改动，改完再保存。" : "";
}

export type JobIntentEvidence = {
  section: "basics" | "work" | "projects" | "learning";
  title: string;
  matched_terms: string[];
};

export type JobIntentCandidate = {
  target: string;
  evidence: JobIntentEvidence[];
};

export type JobIntentSuggestion = {
  schema_version: "job-intent-suggestion-v1";
  profile_revision: number;
  status: "confirmed" | "suggested" | "insufficient";
  target: string | null;
  candidates: JobIntentCandidate[];
};

export class RoleApiError extends Error {
  readonly status: number;
  readonly code: string | null;

  constructor(status: number, code: string | null = null) {
    super(`Role API returned ${status}`);
    this.status = status;
    this.code = code;
  }
}

/** A locally detected mismatch between what was sent and what came back. */
export class PreparationPlanError extends Error {}

function record(value: unknown): Record<string, unknown> {
  if (typeof value !== "object" || value === null || Array.isArray(value)) throw new Error("岗位数据格式无法识别");
  return value as Record<string, unknown>;
}

const ROLE_SOURCE_LINE_BOUNDARY = /\r\n|[\n\r\v\f\x1c-\x1e\x85\u2028\u2029]/;
const ROLE_SOURCE_TRAILING_LINE_BOUNDARY = /(?:\r\n|[\n\r\v\f\x1c-\x1e\x85\u2028\u2029])$/;

export function roleSourceLines(description: string): string[] {
  if (!description) return [];
  const lines = description.split(ROLE_SOURCE_LINE_BOUNDARY);
  if (lines.at(-1) === "" && ROLE_SOURCE_TRAILING_LINE_BOUNDARY.test(description)) {
    lines.pop();
  }
  return lines;
}

function roleDiscoveryProvenance(data: Record<string, unknown>): RoleDiscoveryProvenance | undefined {
  const { discovery_provider, provider_job_id, published_at, fetched_at, availability } = data;
  if ([discovery_provider, provider_job_id, published_at, fetched_at, availability].every(value => value == null)) {
    return undefined;
  }
  if (data.source_kind !== "platform" || data.source_url === null ||
      typeof discovery_provider !== "string" || !/^[a-z][a-z0-9_-]{0,31}$/.test(discovery_provider) ||
      typeof provider_job_id !== "string" || !/^[A-Za-z0-9][A-Za-z0-9._:-]{0,119}$/.test(provider_job_id) ||
      !validProviderDate(fetched_at) || (published_at != null && !validProviderDate(published_at)) ||
      availability !== "listed_at_fetch") {
    throw new Error("岗位来源快照格式无法识别");
  }
  return { discovery_provider, provider_job_id, published_at: published_at ?? null, fetched_at, availability };
}

function validProviderDate(value: unknown): value is string {
  return typeof value === "string" && /(?:Z|[+-]\d\d:\d\d)$/.test(value) && Number.isFinite(Date.parse(value));
}

function role(value: unknown): RoleRecord {
  const data = record(value);
  if (
    typeof data.id !== "string" ||
    !/^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i.test(data.id) ||
    !Number.isSafeInteger(data.revision) ||
    (data.revision as number) < 1 ||
    (data.revision as number) > 100000 ||
    typeof data.title !== "string" ||
    !data.title.trim() || data.title.length > 120 ||
    !(data.company === null || typeof data.company === "string") ||
    !(data.location === null || typeof data.location === "string") ||
    !["manual", "user_url", "platform"].includes(String(data.source_kind)) ||
    !(data.source_url === null || typeof data.source_url === "string") ||
    typeof data.description !== "string" ||
    !data.description.trim() || data.description.length > 12000 ||
    typeof data.content_sha256 !== "string" ||
    !/^[a-f0-9]{64}$/.test(data.content_sha256) ||
    typeof data.created_at !== "string" ||
    !Number.isFinite(Date.parse(data.created_at)) ||
    typeof data.archived !== "boolean"
  ) throw new Error("岗位数据格式无法识别");
  if (data.source_url !== null) {
    const source = new URL(data.source_url as string);
    if (!["http:", "https:"].includes(source.protocol) || source.username || source.password) {
      throw new Error("岗位来源链接无法识别");
    }
  }
  return {
    id: data.id,
    revision: data.revision as number,
    title: data.title,
    company: data.company as string | null,
    location: data.location as string | null,
    source_kind: data.source_kind as RoleRecord["source_kind"],
    source_url: data.source_url as string | null,
    description: data.description,
    content_sha256: data.content_sha256,
    created_at: data.created_at,
    archived: data.archived,
    ...roleDiscoveryProvenance(data),
  };
}

async function request(path: string, init?: RequestInit): Promise<unknown> {
  const response = await readFetch(`${API_ORIGIN}${path}`, {
    cache: "no-store",
    credentials: API_CREDENTIALS,
    ...init,
  });
  if (!response.ok) {
    let code: string | null = null;
    try {
      const body = await response.json();
      if (typeof body?.error?.code === "string" && /^[A-Z_]{1,80}$/.test(body.error.code)) {
        code = body.error.code;
      }
    } catch { /* A non-JSON error still retains its HTTP status. */ }
    throw new RoleApiError(response.status, code);
  }
  if (response.status === 204) return null;
  return response.json();
}

export { request as roleRequest };

export async function fetchJobIntent(): Promise<JobIntentSuggestion> {
  const data = record(await request("/v1/profile/job-intent"));
  if (data.schema_version !== "job-intent-suggestion-v1" ||
      !Number.isSafeInteger(data.profile_revision) || (data.profile_revision as number) < 0 ||
      !["confirmed", "suggested", "insufficient"].includes(String(data.status)) ||
      !(data.target === null || typeof data.target === "string" && data.target.trim().length > 0) ||
      !Array.isArray(data.candidates)) {
    throw new Error("求职方向建议格式无法识别");
  }

  const candidates = data.candidates.map((raw) => {
    const candidate = record(raw);
    if (typeof candidate.target !== "string" || !candidate.target.trim() || !Array.isArray(candidate.evidence) ||
        candidate.evidence.length === 0) {
      throw new Error("求职方向候选格式无法识别");
    }
    const evidence = candidate.evidence.map((rawEvidence) => {
      const item = record(rawEvidence);
      if (!["basics", "work", "projects", "learning"].includes(String(item.section)) ||
          typeof item.title !== "string" || !item.title.trim() ||
          !Array.isArray(item.matched_terms) ||
          !item.matched_terms.every((term) => typeof term === "string" && term.trim().length > 0)) {
        throw new Error("求职方向依据格式无法识别");
      }
      return {
        section: item.section as JobIntentEvidence["section"],
        title: item.title,
        matched_terms: item.matched_terms as string[],
      };
    });
    return { target: candidate.target, evidence };
  });
  if (new Set(candidates.map((candidate) => candidate.target.trim().toLocaleLowerCase())).size !== candidates.length) {
    throw new Error("求职方向候选存在重复项");
  }

  if (data.status === "confirmed") {
    if (typeof data.target !== "string" || candidates.length !== 0) throw new Error("已确认求职方向格式不一致");
  } else if (data.target !== null) {
    throw new Error("待确认求职方向不能包含目标");
  } else if (data.status === "suggested" && candidates.length === 0) {
    throw new Error("求职方向建议缺少候选");
  } else if (data.status === "insufficient" && candidates.length !== 0) {
    throw new Error("求职方向依据不足时不能包含候选");
  }

  return {
    schema_version: "job-intent-suggestion-v1",
    profile_revision: data.profile_revision as number,
    status: data.status as JobIntentSuggestion["status"],
    target: data.target as string | null,
    candidates,
  };
}

export async function fetchRoles(archived = false): Promise<RoleRecord[]> {
  const data = await request(`/v1/roles${archived ? "?archived=true" : ""}`);
  if (!Array.isArray(data)) throw new Error("岗位列表格式无法识别");
  return data.map(role);
}

export async function parseRoleUrl(url: string): Promise<ParsedRole> {
  const data = record(await request("/v1/roles/parse", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ url }),
    signal: AbortSignal.timeout(25000),
  }));
  if (typeof data.title !== "string" || !data.title.trim() || data.title.length > 120 ||
      !(data.company === null || typeof data.company === "string" && data.company.length <= 120) ||
      !(data.location === null || typeof data.location === "string" && data.location.length <= 120) ||
      typeof data.description !== "string" || !data.description.trim() || data.description.length > 12000) {
    throw new Error("招聘页面解析结果格式无法识别");
  }
  return { title: data.title, company: data.company as string | null,
    location: data.location as string | null, description: data.description };
}

export async function fetchRole(id: string): Promise<RoleRecord> {
  return role(await request(`/v1/roles/${encodeURIComponent(id)}`));
}

export type RoleRequirement = {
  requirement_sha256?: string;
  line: number;
  text: string;
  status: "related_background" | "not_mentioned";
  profile_entries: Array<{ id: string; title: string; excerpt?: string }>;
  skill_coverage?: Array<{ name: string; mentioned: boolean }>;
  source_line?: number;
  source_text?: string;
  priority?: "required" | "preferred" | "unspecified";
  /** 这条要求对应的背景原文片段。有值才展示，没有就不渲染这一行。 */
  evidence_snippet?: string;
  /** 针对这条短板的行动建议。有值才展示，前端不生成替代文案。 */
  prep_suggestion?: string;
  dimension?: string;
  dimension_label?: string;
  soft_skill?: boolean;
  constraint?: boolean;
};

export type RoleProfileComparison = {
  schema_version: "role-profile-comparison-v1";
  role_id: string;
  role_revision: number;
  role_sha256: string;
  profile_revision: number;
  profile_sha256: string | null;
  requirements: RoleRequirement[];
  summary: { requirement_count: number; related_background_count: number; not_mentioned_count: number };
  comparison_sha256: string;
  interpretation: "not_mentioned_means_unknown";
};

export type RequirementDecisionStatus = "has_experience" | "no_experience" | "unsure";

export type RoleRequirementDecision = {
  requirement_line: number;
  requirement_sha256: string;
  revision: number;
  is_current: boolean;
  status: RequirementDecisionStatus | null;
  detail: string | null;
  origin: "user_self_report" | null;
};

export type RolePreparationContext = {
  schema_version: "role-preparation-context-v1";
  role: RoleRecord;
  profile: { revision: number; content_sha256: string };
  comparison: RoleProfileComparison;
  decisions?: RoleRequirementDecision[];
  decisions_sha256?: string;
};

export function roleContextMatches(roleId: string, context: RolePreparationContext | null): boolean {
  return context !== null && context.role.id === roleId && context.comparison.role_id === roleId;
}

export type PreparationDeliverable =
  | "gap_report"
  | "skill_recommendations"
  | "interview_checklist";

export type CreatePreparationPlanInput = {
  request_id: string;
  role_id: string;
  role_revision: number;
  role_sha256: string;
  profile_revision: number;
  profile_sha256: string;
  decisions_sha256?: string;
  deliverables: PreparationDeliverable[];
  time_budget_seconds: 600 | 1200 | 1800;
  memory_references?: MemoryReference[];
  followup_task_id?: string;
  followup_answers?: Array<{ line: number; answer: string }>;
  focus?: string;
  interview_date?: string;
};

export type PreparationMemoryCopy = MemoryReference & ProfileFact;

export type PreparationPlanReceipt = {
  id: string;
  created_at: string;
  /* 6bdeb313–521f198a 之间写出的历史草案把岗位要求数组误存进了 snapshot.focus；
     读到这种旧草案时置为 true，前端会按未保存草案重新生成，而不是复用坏快照。 */
  legacy_focus?: true;
  snapshot: {
    schema_version: "interview-preparation-plan-v1" | "interview-preparation-plan-v2";
    decisions_sha256?: string;
    role: { id: string; revision: number; sha256: string; title: string; company: string | null; description: string };
    profile: { version_id: string; revision: number; sha256: string };
    privacy?: ContextPrivacyPreferences;
    preparation_focus: Array<{
      line: number; role_requirement: string; status: "related_background" | "not_mentioned";
      self_report_status?: RequirementDecisionStatus;
      related_background: Array<{ id: string; title: string }>;
    }>;
    deliverables: PreparationDeliverable[];
    time_budget_seconds: 600 | 1200 | 1800;
    memory_selection?: PreparationMemoryCopy[];
    followup_task_id?: string;
    followup_answers?: Array<{ line: number; answer: string }>;
    followup_questions?: Array<{ line: number; prompt: string }>;
    focus?: string;
    interview_date?: string;
    generation: { kind: "deterministic_saved_text_comparison"; external_processing: false; interpretation: "not_mentioned_means_unknown" };
  };
  digest: string;
};

export type PreparationDraftSummary = {
  id: string;
  role_id?: string;
  role_company?: string | null;
  role_title: string;
  created_at: string;
};

export type PreparationDraftGroup = PreparationDraftSummary & { count: number };

const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[1-8][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/i;
const SHA256 = /^[a-f0-9]{64}$/;
const ISO_DATE = /^\d{4}-\d{2}-\d{2}$/;
const DELIVERABLES = new Set(["gap_report", "skill_recommendations", "interview_checklist"]);

export function preparationMemoryReferences(values: PreparationMemoryCopy[] = []): MemoryReference[] {
  return values.map(({ id, revision }) => ({ id, revision }));
}

export function validPreparationMemoryReferences(value: unknown): value is MemoryReference[] {
  if (!Array.isArray(value) || value.length > 5) return false;
  const ids = new Set<string>();
  return value.every((row) => {
    if (!row || typeof row !== "object" || typeof row.id !== "string" || !UUID.test(row.id) ||
        !Number.isSafeInteger(row.revision) || row.revision < 1 || ids.has(row.id)) return false;
    ids.add(row.id);
    return true;
  });
}

function nonempty(value: unknown, max: number): value is string {
  return typeof value === "string" && value.trim().length > 0 && value.length <= max;
}
function revision(value: unknown): value is number {
  return Number.isSafeInteger(value) && (value as number) >= 1 && (value as number) <= 100000;
}
function validSkillCoverage(requirements: unknown[]): boolean {
  return requirements.every((raw) => {
    const { skill_coverage: coverage } = record(raw);
    return coverage === undefined || Array.isArray(coverage) && coverage.every((rawSkill) => {
      const skill = record(rawSkill);
      return nonempty(skill.name, 120) && typeof skill.mentioned === "boolean";
    });
  });
}
function validRequirementDetails(requirements: unknown[], roleDescription?: string): boolean {
  const roleLines = roleDescription === undefined ? null : roleSourceLines(roleDescription);
  return requirements.every((raw) => {
    const requirement = record(raw);
    const sourceLine = requirement.source_line;
    const sourceText = requirement.source_text;
    const priority = requirement.priority;
    if (sourceLine !== undefined && (
      !Number.isSafeInteger(sourceLine) || (sourceLine as number) < 1 ||
      (roleLines !== null && (sourceLine as number) > roleLines.length)
    )) return false;
    if (sourceText !== undefined && !nonempty(sourceText, 12000)) return false;
    if (priority !== undefined &&
        !["required", "preferred", "unspecified"].includes(String(priority))) return false;
    if (roleLines !== null && sourceLine !== undefined && sourceText !== undefined &&
        sourceText !== roleLines[(sourceLine as number) - 1]) return false;
    if (!Array.isArray(requirement.profile_entries)) return false;
    return requirement.profile_entries.every((rawEntry) => {
      const entry = record(rawEntry);
      return entry.excerpt === undefined ||
        nonempty(entry.excerpt, 160);
    });
  });
}
function followupLines(snapshot: Record<string, unknown>, lineCount: number): Set<number> {
  const { followup_task_id: task, followup_answers: answers, followup_questions: questions } = snapshot;
  const lines = new Set<number>();
  if (task === undefined && answers === undefined && questions === undefined) return lines;
  const invalid = () => new Error("准备草案的经历补充与原问题不一致");
  // Older private drafts can display explicit answers without a source task.
  // matchingFollowups never copies those unbound answers into a new submission.
  const historical = task === undefined && questions === undefined &&
    snapshot.schema_version === "interview-preparation-plan-v2" && snapshot.privacy !== undefined &&
    record(snapshot.privacy).use_personal_background === false;
  if ((!historical && (typeof task !== "string" || !UUID.test(task))) || !Array.isArray(answers) ||
      answers.length < 1 || answers.length > 2 ||
      (questions !== undefined && (!Array.isArray(questions) || questions.length !== answers.length))) throw invalid();
  for (const [index, raw] of answers.entries()) {
    const { line, answer } = record(raw);
    if (!revision(line) || line > lineCount || lines.has(line) || typeof answer !== "string" ||
        !answer.trim() || [...answer].length > 400) throw invalid();
    if (Array.isArray(questions)) {
      const question = record(questions[index]);
      if (question.line !== line || typeof question.prompt !== "string" || !question.prompt.trim()) throw invalid();
    }
    lines.add(line);
  }
  return lines;
}

function preparationPlan(value: unknown): PreparationPlanReceipt {
  const data = record(value);
  const snapshot = record(data.snapshot);
  const role = record(snapshot.role);
  const profile = record(snapshot.profile);
  const generation = record(snapshot.generation);
  if (typeof data.id !== "string" || !UUID.test(data.id) || typeof data.created_at !== "string" ||
      !Number.isFinite(Date.parse(data.created_at)) || typeof data.digest !== "string" ||
      !SHA256.test(data.digest) ||
      (snapshot.schema_version === "interview-preparation-plan-v2"
        ? typeof snapshot.decisions_sha256 !== "string" || !SHA256.test(snapshot.decisions_sha256)
        : snapshot.schema_version !== "interview-preparation-plan-v1" || snapshot.decisions_sha256 !== undefined) ||
      typeof role.id !== "string" || !UUID.test(role.id) || !revision(role.revision) ||
      typeof role.sha256 !== "string" || !SHA256.test(role.sha256) ||
      !nonempty(role.title, 120) || !nonempty(role.description, 12000) ||
      !(role.company === null || typeof role.company === "string" && role.company.length <= 120) ||
      typeof profile.version_id !== "string" || !UUID.test(profile.version_id) || !revision(profile.revision) ||
      typeof profile.sha256 !== "string" || !SHA256.test(profile.sha256) ||
      (snapshot.privacy !== undefined && !validContextPrivacy(snapshot.privacy)) ||
      !Array.isArray(snapshot.preparation_focus) ||
      !Array.isArray(snapshot.deliverables) || snapshot.deliverables.length < 1 || snapshot.deliverables.length > 3 ||
      new Set(snapshot.deliverables).size !== snapshot.deliverables.length ||
      !snapshot.deliverables.every((item) => typeof item === "string" && DELIVERABLES.has(item)) ||
      (snapshot.time_budget_seconds !== 600 && snapshot.time_budget_seconds !== 1200 && snapshot.time_budget_seconds !== 1800) ||
      generation.kind !== "deterministic_saved_text_comparison" ||
      generation.external_processing !== false || generation.interpretation !== "not_mentioned_means_unknown") {
    throw new Error("面试准备草案回执格式无法识别");
  }
  const hideBackground = snapshot.privacy?.use_personal_background === false;
  const answered = followupLines(snapshot, snapshot.preparation_focus.length);
  snapshot.preparation_focus.forEach((raw, index) => {
    const item = record(raw);
    // Earlier private drafts cleared the links but retained their old match status.
    if (hideBackground) {
      if (item.status === "related_background" && Array.isArray(item.related_background) && !item.related_background.length) {
        item.status = "not_mentioned";
      }
      delete item.self_report_status;
      delete item.skip_background_question;
      if (answered.has(index + 1)) {
        item.self_report_status = "has_experience";
        item.skip_background_question = true;
      }
    }
    if (item.line !== index + 1 || !nonempty(item.role_requirement, 12000) ||
        !["related_background", "not_mentioned"].includes(String(item.status)) ||
        (item.self_report_status !== undefined && ((snapshot.schema_version !== "interview-preparation-plan-v2" && !answered.has(index + 1)) ||
          typeof item.self_report_status !== "string" || !REQUIREMENT_DECISION_STATUSES.includes(item.self_report_status))) ||
        !Array.isArray(item.related_background) ||
        (hideBackground && item.related_background.length > 0) ||
        (item.status === "related_background") !== (item.related_background.length > 0)) {
      throw new Error("面试准备重点格式无法识别");
    }
    item.related_background.forEach((rawEntry) => {
      const entry = record(rawEntry);
      if (!nonempty(entry.id, 128) || !nonempty(entry.title, 12000)) throw new Error("关联背景格式无法识别");
    });
  });
  if (snapshot.memory_selection !== undefined && (
    hideBackground || !validPreparationMemoryReferences(snapshot.memory_selection) || !snapshot.memory_selection.every((raw) => {
      const item = record(raw);
      return nonempty(item.statement, 1000) && [...item.statement].length <= 500 &&
        (item.evidence_status === "self_reported" || item.evidence_status === "insufficient") &&
        (item.excerpt === null || typeof item.excerpt === "string" &&
          [...item.excerpt].length <= 1000 && item.excerpt.includes(item.statement));
    }))) throw new Error("我的经历版本无法识别");
  /* 6bdeb313 到 521f198a 之间线上写出的历史草案把岗位要求数组误存进了 focus。
     这些旧草案按「没有填写重点」处理，保证仍可打开并重新保存。 */
  if (snapshot.focus !== undefined && typeof snapshot.focus !== "string") {
    delete snapshot.focus;
    data.legacy_focus = true;
  } else if (snapshot.focus !== undefined && !nonempty(snapshot.focus, 1000)) {
    throw new Error("准备重点格式无法识别");
  }
  if (snapshot.interview_date !== undefined &&
      (typeof snapshot.interview_date !== "string" || !ISO_DATE.test(snapshot.interview_date))) {
    throw new Error("面试时间格式无法识别");
  }
  return data as unknown as PreparationPlanReceipt;
}

export async function createPreparationPlan(input: CreatePreparationPlanInput): Promise<PreparationPlanReceipt> {
  const result = preparationPlan(await request("/v1/interview-preparation-plans", {
    method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(input),
  }));
  const { snapshot } = result;
  if (snapshot.role.id !== input.role_id || snapshot.role.revision !== input.role_revision ||
      snapshot.role.sha256 !== input.role_sha256 || snapshot.profile.revision !== input.profile_revision ||
      snapshot.profile.sha256 !== input.profile_sha256 || snapshot.time_budget_seconds !== input.time_budget_seconds ||
      snapshot.decisions_sha256 !== input.decisions_sha256 ||
      snapshot.followup_task_id !== input.followup_task_id ||
      JSON.stringify((snapshot.followup_answers ?? []).map(({ line, answer }) => ({ line, answer }))) !== JSON.stringify(input.followup_answers ?? []) ||
      JSON.stringify(preparationMemoryReferences(snapshot.memory_selection)) !== JSON.stringify((snapshot.privacy?.use_personal_background === false ? [] : input.memory_references ?? []).map(({ id, revision }) => ({ id, revision }))) ||
      JSON.stringify(snapshot.deliverables) !== JSON.stringify(input.deliverables)) {
    throw new PreparationPlanError("面试准备草案版本与本次设置不一致");
  }
  if ((snapshot.interview_date ?? null) !== (input.interview_date || null)) {
    throw new PreparationPlanError("准备服务没有保存这次填写的面试时间，请先清除再生成方案。");
  }
  if ((snapshot.focus ?? null) !== (input.focus ?? null)) {
    throw new PreparationPlanError("准备服务没有保存这次填写的准备重点，请重试。");
  }
  return result;
}

export async function fetchPreparationPlan(id: string): Promise<PreparationPlanReceipt> {
  const result = preparationPlan(await request(`/v1/interview-preparation-plans/${encodeURIComponent(id)}`));
  if (result.id !== id) throw new Error("面试准备草案不一致");
  return result;
}

export async function fetchPreparationDrafts(): Promise<PreparationDraftSummary[]> {
  const items = await request("/v1/interview-preparation-plans");
  if (!Array.isArray(items) || items.length > 12) throw new Error("准备草案列表格式无法识别");
  const ids = new Set<string>();
  return items.map((value) => {
    const data = record(value);
    if (typeof data.id !== "string" || !UUID.test(data.id) || ids.has(data.id) ||
        (data.role_id !== undefined && (typeof data.role_id !== "string" || !UUID.test(data.role_id))) ||
        (data.role_company != null && typeof data.role_company !== "string") ||
        typeof data.role_title !== "string" || !data.role_title.trim() || data.role_title.length > 120 ||
        typeof data.created_at !== "string" || !Number.isFinite(Date.parse(data.created_at))) {
      throw new Error("准备草案列表格式无法识别");
    }
    ids.add(data.id);
    return {
      id: data.id, role_title: data.role_title, created_at: data.created_at,
      ...(data.role_id ? { role_id: data.role_id } : {}),
      ...(data.role_company !== undefined ? { role_company: data.role_company } : {}),
    };
  });
}

// 草案列表按创建时间倒序返回；同一岗位的旧草案只保留最新一条，
// 否则历史页会出现多条标题、入口完全相同的记录。
export function latestDraftsByRole(drafts: PreparationDraftSummary[]): PreparationDraftGroup[] {
  const groups = new Map<string, PreparationDraftGroup>();
  for (const draft of drafts) {
    const key = draft.role_id ?? draft.role_title.trim();
    const existing = groups.get(key);
    if (existing) existing.count += 1;
    else groups.set(key, { ...draft, count: 1 });
  }
  return [...groups.values()];
}

const REQUIREMENT_DECISION_STATUSES = ["has_experience", "no_experience", "unsure"];
const DECISION_HASH = /^[a-f0-9]{64}$/;

function parseRequirementDecisions(
  data: Record<string, unknown>, requirements: RoleRequirement[],
): Pick<RolePreparationContext, "decisions" | "decisions_sha256"> {
  if (data.decisions === undefined && data.decisions_sha256 === undefined) return {};
  const invalid = () => new Error("岗位自述数据格式无法识别");
  if (typeof data.decisions_sha256 !== "string" || !DECISION_HASH.test(data.decisions_sha256) ||
      !Array.isArray(data.decisions) || data.decisions.length !== requirements.length) throw invalid();
  const decisions = data.decisions.map((raw, index) => {
    const item = record(raw);
    if (item.requirement_line !== requirements[index].line ||
        typeof item.requirement_sha256 !== "string" || !DECISION_HASH.test(item.requirement_sha256) ||
        !Number.isSafeInteger(item.revision) || (item.revision as number) < 0 ||
        (item.revision as number) > 100000) throw invalid();

    if (item.is_current === true) {
      if (item.revision === 0 || typeof item.status !== "string" ||
          !REQUIREMENT_DECISION_STATUSES.includes(item.status) || item.origin !== "user_self_report" ||
          typeof item.detail !== "string") throw invalid();
    } else if (item.is_current !== false || item.status !== null || item.origin !== null ||
        item.detail !== null) throw invalid();
    return item as RoleRequirementDecision;
  });
  return { decisions, decisions_sha256: data.decisions_sha256 };
}

export async function fetchRolePreparationContext(id: string): Promise<RolePreparationContext> {
  const data = record(await request("/v1/roles/" + encodeURIComponent(id) + "/preparation-context"));
  const profile = record(data.profile);
  if (data.schema_version !== "role-preparation-context-v1" ||
      !Number.isSafeInteger(profile.revision) || (profile.revision as number) < 1 ||
      typeof profile.content_sha256 !== "string" || !/^[a-f0-9]{64}$/.test(profile.content_sha256)) {
    throw new Error("岗位准备上下文格式无法识别");
  }
  const savedRole = role(data.role);
  const comparison = record(data.comparison);
  if (savedRole.id !== id || comparison.role_id !== savedRole.id || comparison.role_revision !== savedRole.revision ||
      comparison.profile_revision !== profile.revision ||
      comparison.role_sha256 !== savedRole.content_sha256 ||
      comparison.profile_sha256 !== profile.content_sha256 ||
      comparison.schema_version !== "role-profile-comparison-v1" ||
      comparison.interpretation !== "not_mentioned_means_unknown" ||
      !Array.isArray(comparison.requirements) || !validSkillCoverage(comparison.requirements) ||
      !validRequirementDetails(comparison.requirements, savedRole.description)) {
    throw new Error("岗位准备上下文版本不一致");
  }
  return {
    schema_version: "role-preparation-context-v1", role: savedRole,
    profile: { revision: profile.revision as number, content_sha256: profile.content_sha256 },
    comparison: comparison as unknown as RoleProfileComparison,
    ...parseRequirementDecisions(data, comparison.requirements as RoleRequirement[]),
  };
}

export async function saveRoleRequirementDecision(
  { role, profile }: Pick<RolePreparationContext, "role" | "profile">,
  item: RoleRequirementDecision, requestId: string,
  status: RequirementDecisionStatus, detail: string,
): Promise<void> {
  const binding = {
    role_revision: role.revision, role_sha256: role.content_sha256,
    profile_revision: profile.revision, profile_sha256: profile.content_sha256,
    requirement_sha256: item.requirement_sha256,
  };
  const result = record(await request(
    "/v1/roles/" + encodeURIComponent(role.id) + "/requirements/" + item.requirement_line + "/decision",
    {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        ...binding, request_id: requestId, expected_revision: item.revision, status, detail,
      }),
    },
  ));
  if (result.role_id !== role.id || result.requirement_line !== item.requirement_line ||
      result.revision !== item.revision + 1 || result.status !== status ||
      result.origin !== "user_self_report" || typeof result.detail !== "string" ||
      Object.entries(binding).some(([key, value]) => result[key] !== value)) {
    throw new Error("岗位自述保存结果与当前版本不一致");
  }
}

export function validComparisonRequirements(value: unknown): value is RoleRequirement[] {
  return Array.isArray(value) && validSkillCoverage(value) && validRequirementDetails(value) &&
    value.every((item, index) => item.line === index + 1 && nonempty(item.text, 12000) &&
      ["related_background", "not_mentioned"].includes(item.status));
}

export async function fetchRoleProfileComparison(id: string): Promise<RoleProfileComparison> {
  const data = record(await request("/v1/roles/" + encodeURIComponent(id) + "/profile-comparison"));
  if (data.schema_version !== "role-profile-comparison-v1" || data.role_id !== id ||
      !Number.isSafeInteger(data.role_revision) || !Number.isSafeInteger(data.profile_revision) ||
      !Array.isArray(data.requirements) || !validSkillCoverage(data.requirements) ||
      !validRequirementDetails(data.requirements) ||
      data.interpretation !== "not_mentioned_means_unknown") {
    throw new Error("岗位背景对照数据格式无法识别");
  }
  return data as unknown as RoleProfileComparison;
}

export async function saveRole(input: SaveRoleInput): Promise<RoleRecord> {
  const { id, ...payload } = input;
  return role(await request(`/v1/roles/${encodeURIComponent(input.id)}`, {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ ...payload, role_id: id, source_kind: input.source_url ? "user_url" : "manual" }),
  }));
}

export type JobDiscoveryRun = {
  id: string;
  query: string;
  city: string | null;
  status: "queued" | "running" | "succeeded" | "partial" | "failed";
  error_code: string | null;
  scanned_count: number;
  skipped_count: number;
  discovered_count: number;
  created_at: string;
  started_at?: string | null;
  updated_at: string;
};

export type JobPostingRecommendation = {
  recommendation_reason?: { skill: string; profile_title: string } | null;
  platform: "nowcoder";
  platform_job_id: number;
  title: string;
  company: string | null;
  city: string | null;
  salary: string | null;
  salary_min?: number | null;
  salary_max?: number | null;
  salary_months?: number | null;
  salary_bucket?: string | null;
  experience?: string | null;
  education?: string | null;
  industry?: string | null;
  company_size?: string | null;
  summary?: string | null;
  requirements: string;
  duties: string;
  career: string | null;
  source_url: string;
  fetched_at: string;
  deliver_end: string | null;
  status: "active" | "expired" | "unknown";
};

export type JobDiscoveryPlatform = {
  platform: "nowcoder";
  status: "available" | "temporarily_unavailable" | "user_action_required";
  error_code: string | null;
  last_success_at: string | null;
  last_success_run: JobDiscoveryRun | null;
  latest_run: JobDiscoveryRun | null;
  records: JobPostingRecommendation[];
};

export type JobDiscoverySnapshot = {
  schema_version: "job-discovery-snapshot-v1";
  comparison_available?: true;
  platforms: JobDiscoveryPlatform[];
};

function discoveryRun(value: unknown): JobDiscoveryRun {
  const data = record(value);
  if (typeof data.id !== "string" || !UUID.test(data.id) ||
      !nonempty(data.query, 120) || !(data.city === null || typeof data.city === "string" && data.city.length <= 120) ||
      !["queued", "running", "succeeded", "partial", "failed"].includes(String(data.status)) ||
      !(data.error_code === null || typeof data.error_code === "string" && /^[a-z_]{1,64}$/.test(data.error_code)) ||
      ![data.scanned_count, data.skipped_count, data.discovered_count].every((value) => Number.isSafeInteger(value) && (value as number) >= 0) ||
      !timestamp(data.created_at) || !timestamp(data.updated_at) ||
      (data.started_at != null && !timestamp(data.started_at))) {
    throw new Error("岗位查找状态格式无法识别");
  }
  return data as unknown as JobDiscoveryRun;
}

function jobPosting(value: unknown): JobPostingRecommendation {
  const data = record(value);
  if (data.platform !== "nowcoder" || !Number.isSafeInteger(data.platform_job_id) ||
      (data.platform_job_id as number) <= 0 || !nonempty(data.title, 120) ||
      !(data.company === null || typeof data.company === "string" && data.company.length <= 120) ||
      !(data.city === null || typeof data.city === "string" && Array.from(data.city).length <= 500) ||
      !(data.salary === null || typeof data.salary === "string" && data.salary.length <= 120) ||
      typeof data.requirements !== "string" || data.requirements.length > 12000 ||
      typeof data.duties !== "string" || data.duties.length > 12000 ||
      !(data.career === null || typeof data.career === "string" && data.career.length <= 120) ||
      typeof data.source_url !== "string" || !timestamp(data.fetched_at) ||
      !(data.deliver_end === null || timestamp(data.deliver_end)) ||
      !["active", "expired", "unknown"].includes(String(data.status))) {
    throw new Error("岗位推荐格式无法识别");
  }
  if (data.source_url !== `https://www.nowcoder.com/jobs/detail/${data.platform_job_id}`) {
    throw new Error("岗位来源链接无法识别");
  }
  const posting = data as unknown as JobPostingRecommendation;
  for (const field of ["salary_min", "salary_max", "salary_months"] as const) {
    const item = data[field];
    if (item !== undefined && item !== null && (typeof item !== "number" || !Number.isFinite(item) || item < 0)) {
      throw new Error("岗位薪资格式无法识别");
    }
  }
  for (const field of ["salary_bucket", "experience", "education", "industry", "company_size", "summary"] as const) {
    const item = data[field];
    if (item !== undefined && item !== null && (typeof item !== "string" || item.length > 1200)) {
      throw new Error("岗位元数据格式无法识别");
    }
  }
  const rawReason = data.recommendation_reason;
  if (rawReason === undefined) return posting;
  const reason = typeof rawReason === "object" && rawReason !== null && !Array.isArray(rawReason)
    ? record(rawReason) : {};
  const recommendation_reason = nonempty(reason.skill, 60) &&
    nonempty(reason.profile_title, 240) && Array.from(reason.profile_title).length <= 120
    ? { skill: reason.skill, profile_title: reason.profile_title }
    : null;
  return { ...posting, recommendation_reason };
}

export type NowcoderComparison = {
  job_id: number;
  fetched_at: string;
  profile_revision: number;
  requirements: RoleRequirement[];
};

export async function fetchNowcoderComparison(
  item: JobPostingRecommendation,
  signal: AbortSignal,
): Promise<NowcoderComparison> {
  const query = new URLSearchParams({ fetched_at: item.fetched_at });
  const data = record(await request(
    "/v1/jobs/nowcoder/" + item.platform_job_id + "/comparison?" + query,
    { signal: AbortSignal.any([signal, AbortSignal.timeout(8000)]) },
  ));
  if (data.job_id !== item.platform_job_id || data.fetched_at !== item.fetched_at ||
      !Number.isSafeInteger(data.profile_revision) || (data.profile_revision as number) < 0 ||
      !Array.isArray(data.requirements) || !validSkillCoverage(data.requirements) ||
      !validRequirementDetails(data.requirements)) {
    throw new Error("岗位背景对照数据格式无法识别");
  }
  for (const [index, raw] of data.requirements.entries()) {
    const requirement = record(raw);
    if (requirement.line !== index + 1 || !nonempty(requirement.text, 12000) ||
        !["related_background", "not_mentioned"].includes(String(requirement.status)) ||
        !(requirement.profile_entries as unknown[]).every((entry) => nonempty(record(entry).title, 1024))) {
      throw new Error("岗位要求数据格式无法识别");
    }
  }
  return data as unknown as NowcoderComparison;
}

export async function saveNowcoderRole(item: JobPostingRecommendation, requestId: string): Promise<RoleRecord> {
  const result = role(await request(`/v1/jobs/nowcoder/${item.platform_job_id}/save`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ request_id: requestId, fetched_at: item.fetched_at }),
  }));
  if (result.source_url !== item.source_url) throw new Error("岗位保存结果与原岗位不一致");
  return result;
}

export async function fetchJobDiscovery(): Promise<JobDiscoverySnapshot> {
  const data = record(await request("/v1/jobs"));
  if (data.schema_version !== "job-discovery-snapshot-v1" || !Array.isArray(data.platforms)) {
    throw new Error("岗位推荐状态格式无法识别");
  }
  return {
    schema_version: "job-discovery-snapshot-v1",
    ...(data.comparison_available === true ? { comparison_available: true as const } : {}),
    platforms: data.platforms.filter((raw) => record(raw).platform === "nowcoder").map((raw) => {
      const platform = record(raw);
      if (!["available", "temporarily_unavailable", "user_action_required"].includes(String(platform.status)) ||
          !(platform.error_code === null || typeof platform.error_code === "string" && /^[a-z_]{1,64}$/.test(platform.error_code)) ||
          !(platform.last_success_at === null || timestamp(platform.last_success_at)) ||
          !(platform.last_success_run === null || typeof platform.last_success_run === "object" && !Array.isArray(platform.last_success_run)) ||
          !(platform.latest_run === null || typeof platform.latest_run === "object" && !Array.isArray(platform.latest_run)) ||
          !Array.isArray(platform.records)) {
        throw new Error("岗位平台状态格式无法识别");
      }
      return {
        platform: platform.platform as JobDiscoveryPlatform["platform"],
        status: platform.status as JobDiscoveryPlatform["status"],
        error_code: platform.error_code as string | null,
        last_success_at: platform.last_success_at as string | null,
        last_success_run: platform.last_success_run === null ? null : discoveryRun(platform.last_success_run),
        latest_run: platform.latest_run === null ? null : discoveryRun(platform.latest_run),
        records: platform.records.map(jobPosting),
      };
    }),
  };
}

export async function createJobDiscovery(
  query: string,
  city: string | null,
): Promise<JobDiscoveryRun> {
  return discoveryRun(await request("/v1/jobs/discover", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ request_id: crypto.randomUUID(), query, city, limit: 30, platform: "nowcoder" }),
  }));
}

export async function setJobDismissal(platformJobId: number, dismissed: boolean): Promise<void> {
  if (!Number.isSafeInteger(platformJobId) || platformJobId <= 0) throw new Error("岗位推荐标识无效");
  await request("/v1/jobs/dismissals", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ platform: "nowcoder", platform_job_id: platformJobId, dismissed }),
  });
}

export async function fetchJobDiscoveryRun(id: string): Promise<JobDiscoveryRun> {
  if (!UUID.test(id)) throw new Error("岗位查找编号无法识别");
  return discoveryRun(await request(`/v1/jobs/discovery-runs/${encodeURIComponent(id)}`));
}

function timestamp(value: unknown): value is string {
  return typeof value === "string" && value.length <= 40 && Number.isFinite(Date.parse(value));
}
