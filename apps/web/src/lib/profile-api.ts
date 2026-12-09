import { API_CREDENTIALS, API_ORIGIN } from "./api-credentials.ts";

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

export type ProfileChange = {
  revision: number;
  created_at: string;
  changed_sections: Array<"基本信息" | "工作经历" | "项目经历" | "学习经历">;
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

function optionalText(value: unknown): string {
  return value === undefined || value === null ? "" : text(value);
}

const SCHOOL = /(大学|学院|学校|中学|高中|职业技术|职业学院)/;

function splitLegacyEducation(entry: ProfileEntry): ProfileEntry {
  if (entry.organization.trim()) return entry;
  const match = /^(.{2,80}?)\s*[-–—]\s*(.{1,120})$/.exec(entry.title);
  if (!match || !SCHOOL.test(match[1]!)) return entry;
  return { ...entry, organization: match[1]!.trim(), title: match[2]!.trim() };
}

function stripRepeatedHeader(entry: ProfileEntry): ProfileEntry {
  const lines = entry.description.split("\n");
  if (!lines.length) return entry;
  const compact = (value: string) => value.replace(/\s+/g, "").replace(/[·|｜\-–—]/g, "");
  const parts = [entry.organization, entry.title, entry.period].map((value) => value.trim()).filter(Boolean);
  if (!parts.length) return entry;
  const candidates = new Set<string>([
    compact(parts.join("")),
    compact([entry.organization, entry.title].filter(Boolean).join("")),
    compact([entry.title, entry.period].filter(Boolean).join("")),
    compact(entry.title),
  ]);
  if (!candidates.has(compact(lines[0]!.trim()))) return entry;
  const description = lines.slice(1).join("\n").trim();
  return description ? { ...entry, description } : entry;
}

function entry(value: unknown): ProfileEntry {
  const data = record(value);
  return stripRepeatedHeader(splitLegacyEducation({
    id: text(data.id),
    title: text(data.title),
    organization: optionalText(data.organization),
    period: optionalText(data.period),
    description: text(data.description),
  }));
}

function profile(value: unknown): PersonalProfile {
  const data = record(value);
  const basics = data.basics === undefined ? {} : record(data.basics);
  const work = data.work === undefined ? [] : data.work;
  const projects = data.projects === undefined ? [] : data.projects;
  const learning = data.learning === undefined ? [] : data.learning;
  if (!Array.isArray(work) || !Array.isArray(projects) || !Array.isArray(learning)) {
    throw new Error("档案数据格式无法识别");
  }
  return {
    basics: {
      city: basics.city === undefined ? "" : text(basics.city),
      target: basics.target === undefined ? "" : text(basics.target),
      summary: basics.summary === undefined ? "" : text(basics.summary),
    },
    work: work.map(entry),
    projects: projects.map(entry),
    learning: learning.map(entry),
  };
}

async function request(path: string, init?: RequestInit): Promise<unknown> {
  const response = await fetch(`${API_ORIGIN}${path}`, {
    cache: "no-store",
    credentials: API_CREDENTIALS,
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

export async function fetchProfileChanges(limit = 8): Promise<ProfileChange[]> {
  const data = await request(`/v1/profile/changes?limit=${encodeURIComponent(String(limit))}`);
  if (!Array.isArray(data)) throw new Error("简历与经历更新记录格式无法识别");
  return data.map((item) => {
    const value = record(item);
    const allowed = new Set(["基本信息", "工作经历", "项目经历", "学习经历"]);
    if (!Number.isSafeInteger(value.revision) || (value.revision as number) < 1 ||
        typeof value.created_at !== "string" || !Number.isFinite(Date.parse(value.created_at)) ||
        !Array.isArray(value.changed_sections) ||
        value.changed_sections.some((section) => typeof section !== "string" || !allowed.has(section))) {
      throw new Error("简历与经历更新记录格式无法识别");
    }
    return value as unknown as ProfileChange;
  });
}

export async function saveProfile(
  revision: number,
  content: PersonalProfile,
  requestId: string,
  reviewedResume = false,
): Promise<ProfileSnapshot> {
  const data = record(await request(reviewedResume ? "/v1/profile/import-resume" : "/v1/profile", {
    method: reviewedResume ? "POST" : "PUT",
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
