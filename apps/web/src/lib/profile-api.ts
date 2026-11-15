const API_ORIGIN = "http://127.0.0.1:8000";

export type ProfileEntry = {
  id: string;
  title: string;
  organization: string;
  period: string;
  description: string;
};

export type PersonalProfile = {
  basics: { city: string; target: string; summary: string };
  work: ProfileEntry[];
  projects: ProfileEntry[];
  learning: ProfileEntry[];
};

export type ProfileSnapshot = {
  revision: number;
  content: PersonalProfile | null;
  created_at?: string;
};

export class ProfileApiError extends Error {
  readonly status: number;

  constructor(status: number) {
    super(`Profile API returned ${status}`);
    this.status = status;
  }
}

export const EMPTY_PROFILE: PersonalProfile = {
  basics: { city: "", target: "", summary: "" },
  work: [],
  projects: [],
  learning: [],
};

function record(value: unknown): Record<string, unknown> {
  if (typeof value !== "object" || value === null || Array.isArray(value)) throw new Error("档案数据格式无法识别");
  return value as Record<string, unknown>;
}

function text(value: unknown): string {
  if (typeof value !== "string") throw new Error("档案数据格式无法识别");
  return value;
}

function entry(value: unknown): ProfileEntry {
  const data = record(value);
  return {
    id: text(data.id),
    title: text(data.title),
    organization: text(data.organization),
    period: text(data.period),
    description: text(data.description),
  };
}

function profile(value: unknown): PersonalProfile {
  const data = record(value);
  const basics = record(data.basics);
  if (!Array.isArray(data.work) || !Array.isArray(data.projects) || !Array.isArray(data.learning)) {
    throw new Error("档案数据格式无法识别");
  }
  return {
    basics: { city: text(basics.city), target: text(basics.target), summary: text(basics.summary) },
    work: data.work.map(entry),
    projects: data.projects.map(entry),
    learning: data.learning.map(entry),
  };
}

async function request(path: string, init?: RequestInit): Promise<unknown> {
  const response = await fetch(`${API_ORIGIN}${path}`, {
    cache: "no-store",
    signal: AbortSignal.timeout(8000),
    ...init,
  });
  if (!response.ok) throw new ProfileApiError(response.status);
  return response.json();
}

export async function fetchProfile(): Promise<ProfileSnapshot> {
  const data = record(await request("/v1/profile"));
  if (!Number.isSafeInteger(data.revision) || (data.revision as number) < 0) throw new Error("档案版本无法识别");
  return {
    revision: data.revision as number,
    content: data.content === null ? null : profile(data.content),
    ...(typeof data.created_at === "string" ? { created_at: data.created_at } : {}),
  };
}

export async function saveProfile(
  revision: number,
  content: PersonalProfile,
  requestId: string,
): Promise<ProfileSnapshot> {
  const data = record(await request("/v1/profile", {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      request_id: requestId,
      expected_revision: revision,
      content,
    }),
  }));
  if (!Number.isSafeInteger(data.revision) || (data.revision as number) !== revision + 1) {
    throw new Error("保存结果版本无法识别");
  }
  return {
    revision: data.revision as number,
    content: profile(data.content),
    ...(typeof data.created_at === "string" ? { created_at: data.created_at } : {}),
  };
}
