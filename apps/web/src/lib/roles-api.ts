const API_ORIGIN = "http://127.0.0.1:8000";

export type RoleRecord = {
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

export type SaveRoleInput = Omit<RoleRecord, "revision" | "content_sha256" | "created_at" | "archived"> & {
  expected_revision: number;
  request_id: string;
  archived?: boolean;
};

export type ParsedRole = { title: string; company: string | null; location: string | null; description: string };

export class RoleApiError extends Error {
  readonly status: number;
  readonly code: string | null;

  constructor(status: number, code: string | null = null) {
    super(`Role API returned ${status}`);
    this.status = status;
    this.code = code;
  }
}

function record(value: unknown): Record<string, unknown> {
  if (typeof value !== "object" || value === null || Array.isArray(value)) throw new Error("岗位数据格式无法识别");
  return value as Record<string, unknown>;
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
  };
}

async function request(path: string, init?: RequestInit): Promise<unknown> {
  const response = await fetch(`${API_ORIGIN}${path}`, {
    cache: "no-store",
    signal: AbortSignal.timeout(8000),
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
  return response.json();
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

export type RoleProfileComparison = {
  schema_version: "role-profile-comparison-v1";
  role_id: string;
  role_revision: number;
  role_sha256: string;
  profile_revision: number;
  profile_sha256: string | null;
  requirements: Array<{ line: number; text: string; status: "related_background" | "not_mentioned"; profile_entries: Array<{ id: string; title: string }> }>;
  summary: { requirement_count: number; related_background_count: number; not_mentioned_count: number };
  comparison_sha256: string;
  interpretation: "not_mentioned_means_unknown";
};

export type RolePreparationContext = {
  schema_version: "role-preparation-context-v1";
  role: RoleRecord;
  profile: { revision: number; content_sha256: string };
  comparison: RoleProfileComparison;
};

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
  deliverables: PreparationDeliverable[];
  time_budget_seconds: 600 | 1200;
};

export type PreparationPlanReceipt = {
  id: string;
  created_at: string;
  snapshot: {
    schema_version: "interview-preparation-plan-v1";
    role: { id: string; revision: number; title: string; company: string | null };
    profile: { version_id: string; revision: number };
    preparation_focus: Array<{
      line: number; role_requirement: string; status: "related_background" | "not_mentioned";
      related_background: Array<{ id: string; title: string }>;
    }>;
    deliverables: PreparationDeliverable[];
    time_budget_seconds: 600 | 1200;
    generation: { kind: "deterministic_saved_text_comparison"; external_processing: false };
  };
  digest: string;
};

export async function createPreparationPlan(
  input: CreatePreparationPlanInput,
): Promise<PreparationPlanReceipt> {
  const data = record(await request("/v1/interview-preparation-plans", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(input),
  }));
  const snapshot = record(data.snapshot);
  const role = record(snapshot.role);
  const profile = record(snapshot.profile);
  const generation = record(snapshot.generation);
  if (typeof data.id !== "string" || typeof data.created_at !== "string" ||
      !Number.isFinite(Date.parse(data.created_at)) || typeof data.digest !== "string" ||
      !/^[a-f0-9]{64}$/.test(data.digest) ||
      snapshot.schema_version !== "interview-preparation-plan-v1" ||
      role.id !== input.role_id || role.revision !== input.role_revision ||
      typeof role.title !== "string" ||
      !(role.company === null || typeof role.company === "string") ||
      profile.revision !== input.profile_revision ||
      !Array.isArray(snapshot.preparation_focus) ||
      JSON.stringify(snapshot.deliverables) !== JSON.stringify(input.deliverables) ||
      snapshot.time_budget_seconds !== input.time_budget_seconds ||
      generation.kind !== "deterministic_saved_text_comparison" ||
      generation.external_processing !== false) {
    throw new Error("面试准备草案回执格式无法识别");
  }
  return data as unknown as PreparationPlanReceipt;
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
  if (comparison.role_id !== savedRole.id || comparison.role_revision !== savedRole.revision ||
      comparison.profile_revision !== profile.revision ||
      comparison.role_sha256 !== savedRole.content_sha256 ||
      comparison.profile_sha256 !== profile.content_sha256 ||
      comparison.schema_version !== "role-profile-comparison-v1" ||
      comparison.interpretation !== "not_mentioned_means_unknown" ||
      !Array.isArray(comparison.requirements)) {
    throw new Error("岗位准备上下文版本不一致");
  }
  return {
    schema_version: "role-preparation-context-v1", role: savedRole,
    profile: { revision: profile.revision as number, content_sha256: profile.content_sha256 },
    comparison: comparison as unknown as RoleProfileComparison,
  };
}

export async function fetchRoleProfileComparison(id: string): Promise<RoleProfileComparison> {
  const data = record(await request("/v1/roles/" + encodeURIComponent(id) + "/profile-comparison"));
  if (data.schema_version !== "role-profile-comparison-v1" || data.role_id !== id ||
      !Number.isSafeInteger(data.role_revision) || !Number.isSafeInteger(data.profile_revision) ||
      !Array.isArray(data.requirements) || data.interpretation !== "not_mentioned_means_unknown") {
    throw new Error("岗位背景对照数据格式无法识别");
  }
  return data as unknown as RoleProfileComparison;
}

export async function saveRole(input: SaveRoleInput): Promise<RoleRecord> {
  const { id, ...payload } = input;
  return role(await request(`/v1/roles/${encodeURIComponent(input.id)}`, {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ ...payload, role_id: id }),
  }));
}
