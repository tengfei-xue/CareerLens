import { API_CREDENTIALS, API_ORIGIN } from "./api-credentials.ts";
import { readFetch } from "./read-retry.ts";

export type ProfileEntry = {
  id: string;
  title: string;
  organization: string;
  period: string;
  description: string;
  format?: "structured" | "bullets" | "paragraph";
  summary?: string;
  tags?: string[];
  degree?: string;
  link?: string;
};

export type PersonalProfile = {
  basics: { city: string; target: string; summary: string; job_city: string };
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
  basics: { city: "", target: "", summary: "", job_city: "" },
  work: [],
  projects: [],
  learning: [],
};

/* 弹窗里什么都没改就点「保存经历 / 完成」，原来会真的发一次写请求，页面顶部还显示「已保存」。
   用户没改任何东西却被告知保存成功，会以为刚才的输入已经落库。
   新增内容（没有原值）不算「没改动」：那时字段本来就空，拦下来反而挡住正常的必填校验。 */
export function profileDraftSaveHint(original: unknown, current: unknown): string {
  if (!original) return "";
  return JSON.stringify(original) === JSON.stringify(current) ? "还没有改动，改完再保存。" : "";
}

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

// PDF font maps can leave private-use or control code points in saved resumes.
// They render as tofu boxes and carry no readable content, so drop them on read.
function cleanText(value: string): string {
  return Array.from(value)
    .filter((character) => {
      const code = character.codePointAt(0)!;
      if (character === "\n" || character === "\t") return true;
      return !(
        code < 0x20 ||
        (code >= 0x7f && code <= 0x9f) ||
        (code >= 0x200b && code <= 0x200f) ||
        (code >= 0x202a && code <= 0x202e) ||
        (code >= 0x2060 && code <= 0x2064) ||
        code === 0xfeff ||
        (code >= 0xd800 && code <= 0xdfff) ||
        (code >= 0xe000 && code <= 0xf8ff) ||
        (code >= 0xf0000 && code <= 0xffffd) ||
        (code >= 0x100000 && code <= 0x10fffd)
      );
    })
    .join("");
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
  if (data.format !== undefined && !["structured", "bullets", "paragraph"].includes(String(data.format))) throw new Error("经历格式无法识别");
  if (data.tags !== undefined && (!Array.isArray(data.tags) || data.tags.some((tag) => typeof tag !== "string"))) throw new Error("经历标签无法识别");
  return stripRepeatedHeader(splitLegacyEducation({
    id: text(data.id),
    title: cleanText(text(data.title)),
    organization: cleanText(optionalText(data.organization)),
    period: cleanText(optionalText(data.period)),
    description: cleanText(text(data.description)),
    ...(data.format !== undefined ? { format: data.format as ProfileEntry["format"] } : {}),
    ...(data.summary !== undefined ? { summary: cleanText(text(data.summary)) } : {}),
    ...(data.tags !== undefined ? { tags: (data.tags as string[]).map(cleanText) } : {}),
    ...(data.degree !== undefined ? { degree: cleanText(text(data.degree)) } : {}),
    ...(data.link !== undefined ? { link: cleanText(text(data.link)) } : {}),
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
      city: cleanText(basics.city === undefined ? "" : text(basics.city)),
      target: cleanText(basics.target === undefined ? "" : text(basics.target)),
      summary: cleanText(basics.summary === undefined ? "" : text(basics.summary)),
      job_city: cleanText(optionalText(basics.job_city)),
    },
    work: work.map(entry),
    projects: projects.map(entry),
    learning: learning.map(entry),
  };
}

async function request(path: string, init?: RequestInit): Promise<unknown> {
  const response = await readFetch(`${API_ORIGIN}${path}`, {
    cache: "no-store",
    credentials: API_CREDENTIALS,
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
  if (!Array.isArray(data)) throw new Error("个人背景更新记录格式无法识别");
  return data.map((item) => {
    const value = record(item);
    const allowed = new Set(["基本信息", "工作经历", "项目经历", "学习经历"]);
    if (!Number.isSafeInteger(value.revision) || (value.revision as number) < 1 ||
        typeof value.created_at !== "string" || !Number.isFinite(Date.parse(value.created_at)) ||
        !Array.isArray(value.changed_sections) ||
        value.changed_sections.some((section) => typeof section !== "string" || !allowed.has(section))) {
      throw new Error("个人背景更新记录格式无法识别");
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
