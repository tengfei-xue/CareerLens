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

export class RoleApiError extends Error {
  readonly status: number;

  constructor(status: number) {
    super(`Role API returned ${status}`);
    this.status = status;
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
  if (!response.ok) throw new RoleApiError(response.status);
  return response.json();
}

export async function fetchRoles(archived = false): Promise<RoleRecord[]> {
  const data = await request(`/v1/roles${archived ? "?archived=true" : ""}`);
  if (!Array.isArray(data)) throw new Error("岗位列表格式无法识别");
  return data.map(role);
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
  profile: {
    id: string; revision: number; schema_version: string; content: Record<string, unknown>;
    content_sha256: string; created_at: string;
  };
  comparison: RoleProfileComparison;
};

export async function fetchRolePreparationContext(id: string): Promise<RolePreparationContext> {
  const data = record(await request("/v1/roles/" + encodeURIComponent(id) + "/preparation-context"));
  const profile = record(data.profile);
  if (data.schema_version !== "role-preparation-context-v1" ||
      !Number.isSafeInteger(profile.revision) || (profile.revision as number) < 1 ||
      typeof profile.id !== "string" || typeof profile.schema_version !== "string" ||
      typeof profile.content_sha256 !== "string" || !/^[a-f0-9]{64}$/.test(profile.content_sha256) ||
      typeof profile.created_at !== "string" || !Number.isFinite(Date.parse(profile.created_at))) {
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
    profile: {
      id: profile.id, revision: profile.revision as number, schema_version: profile.schema_version,
      content: record(profile.content), content_sha256: profile.content_sha256, created_at: profile.created_at,
    },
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
