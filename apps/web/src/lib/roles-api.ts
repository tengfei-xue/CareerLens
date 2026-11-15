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
};

export type SaveRoleInput = Omit<RoleRecord, "revision" | "content_sha256" | "created_at"> & {
  expected_revision: number;
  request_id: string;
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
    !Number.isSafeInteger(data.revision) ||
    (data.revision as number) < 1 ||
    typeof data.title !== "string" ||
    !(data.company === null || typeof data.company === "string") ||
    !(data.location === null || typeof data.location === "string") ||
    !["manual", "user_url", "platform"].includes(String(data.source_kind)) ||
    !(data.source_url === null || typeof data.source_url === "string") ||
    typeof data.description !== "string" ||
    typeof data.content_sha256 !== "string" ||
    !/^[a-f0-9]{64}$/.test(data.content_sha256) ||
    typeof data.created_at !== "string"
  ) throw new Error("岗位数据格式无法识别");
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

export async function fetchRoles(): Promise<RoleRecord[]> {
  const data = await request("/v1/roles");
  if (!Array.isArray(data)) throw new Error("岗位列表格式无法识别");
  return data.map(role);
}

export async function fetchRole(id: string): Promise<RoleRecord> {
  return role(await request(`/v1/roles/${encodeURIComponent(id)}`));
}

export async function saveRole(input: SaveRoleInput): Promise<RoleRecord> {
  const { id, ...payload } = input;
  return role(await request(`/v1/roles/${encodeURIComponent(input.id)}`, {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ ...payload, role_id: id }),
  }));
}
