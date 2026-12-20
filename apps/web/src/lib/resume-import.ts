import { API_CREDENTIALS, API_ORIGIN } from "./api-credentials.ts";
import type { PersonalProfile, ProfileEntry } from "./profile-api.ts";
import { cleanDescription, decodeDescription } from "./profile-entry-view.ts";
import { sessionFetch } from "./session-fetch.ts";

export type ResumeSection = "work" | "projects" | "learning" | "summary" | "unassigned";
export type ResumeEntry = ProfileEntry & { section: ResumeSection; selected: boolean };
export type ResumePreview = {
  schema_version: "resume-preview-v1"; sha256: string; page_count: number; text: string;
  basics: PersonalProfile["basics"]; entries: ResumeEntry[]; warnings: string[];
};
export const MAX_RESUME_BYTES = 2 * 1024 * 1024;

const messages: Record<string, string> = {
  RESUME_EMPTY: "文件没有内容，请重新选择。",
  RESUME_FILE_TOO_LARGE: "文件超过 2 MB，请精简简历后重试。",
  RESUME_NO_TEXT: "没有读到可用文字。扫描版或图片简历需要先转为可复制文字的 PDF，也可使用 TXT 或 Markdown。",
  RESUME_ENCRYPTED: "此 PDF 已加密，请在本机解除密码后重新选择。",
  RESUME_PAGE_LIMIT: "简历最多支持 20 页，请精简后重试。",
  RESUME_TEXT_TOO_LONG: "简历文字超过 60,000 字符，请精简后重试。",
  RESUME_TOO_MANY_SECTIONS: "简历段落过多，请合并相关内容后重试。",
  RESUME_ENCODING: "无法读取文件编码。请另存为 UTF-8 或 UTF-16 文本后重试。",
  RESUME_UNSUPPORTED_FORMAT: "请选择 PDF、TXT 或 Markdown 文件。",
  RESUME_INVALID_PDF: "PDF 无法读取，请重新导出或改用 TXT / Markdown。",
  RESUME_PARSE_TIMEOUT: "解析超时，请精简文件或改用文本格式重试。",
  RESUME_BUSY: "正在处理其他简历，请稍后重试。",
};

export async function parseResume(file: File): Promise<ResumePreview> {
  const extension = file.name.split(".").at(-1)?.toLowerCase();
  if (!["pdf", "txt", "md"].includes(extension ?? "")) throw new Error(messages.RESUME_UNSUPPORTED_FORMAT);
  if (!file.size) throw new Error(messages.RESUME_EMPTY);
  if (file.size > MAX_RESUME_BYTES) throw new Error(messages.RESUME_FILE_TOO_LARGE);
  const result = await sessionFetch(`${API_ORIGIN}/v1/profile/parse-resume?file_format=${extension}`, {
    credentials: API_CREDENTIALS,
    method: "POST", body: file, cache: "no-store", signal: AbortSignal.timeout(25000),
    headers: { "Content-Type": extension === "pdf" ? "application/pdf" : "text/plain" },
  });
  if (!result.ok) {
    const body = await result.json().catch(() => null);
    throw new Error(messages[body?.error?.code] ?? "简历解析未完成，文件未保存。请稍后重试或手动填写个人背景。");
  }
  const data = await result.json();
  const string = (value: unknown, max: number) => typeof value === "string" && value.length <= max;
  if (data?.schema_version !== "resume-preview-v1" || !/^[a-f0-9]{64}$/.test(data.sha256) ||
      !Number.isInteger(data.page_count) || data.page_count < 1 || data.page_count > 20 ||
      !string(data.text, 60000) || !string(data.basics?.city, 80) || !string(data.basics?.target, 160) || !string(data.basics?.summary, 1200) ||
      !Array.isArray(data.entries) || !data.entries.length || data.entries.length > 60 ||
      !Array.isArray(data.warnings) || data.warnings.some((w: unknown) => typeof w !== "string") ||
      data.entries.some((entry: ResumeEntry) => !entry || !string(entry.id, 64) ||
        !["work", "projects", "learning", "unassigned"].includes(entry.section) ||
        !string(entry.title, 160) || !string(entry.description, 2400) || !string(entry.organization, 160) || !string(entry.period, 80)) ||
      new Set(data.entries.map((entry: ResumeEntry) => entry.id)).size !== data.entries.length) {
    throw new Error("解析结果格式无法识别，请重新选择文件或手动填写。");
  }
  return { ...data, entries: data.entries.map((entry: ResumeEntry) => ({ ...entry, selected: true })) };
}

export type ResumeMerge = { content: PersonalProfile; added: number; duplicates: number; error: string | null };

/**
 * A parsed entry repeats its own organization, title and period as the first
 * line of its description. Those fields are already shown above it, so the
 * repeat is noise on screen and, more importantly, it keeps a re-imported
 * entry from matching the same experience already saved: the saved entry
 * carries the body only. Strip it here so the display and the duplicate check
 * share one definition of "the same content".
 */
export function stripRedundantDescription(
  entry: Pick<ProfileEntry, "organization" | "title" | "period" | "description">,
): string {
  const parts = [entry.organization, entry.title, entry.period, ...entry.title.split(/\s+/)]
    .map((part) => part?.trim()).filter(Boolean) as string[];
  return entry.description.split("\n").filter((line) => {
    const value = line.trim();
    if (!value) return false;
    return !parts.some((part) => value === part || value.startsWith(part + " ") ||
      value.startsWith(part + "·") || value.includes(part) && parts.length >= 3 &&
      value.length <= parts.join(" ").length + 12);
  }).join("\n").trim();
}

/** 解析结果按它自己的分类清洗（折行合并、技术栈行搬进标签、首段识别成概述），只在保存前做一次。 */
function cleanedEntry(value: ResumeEntry): ProfileEntry {
  if (value.section !== "work" && value.section !== "projects" && value.section !== "learning") return value;
  if (value.format) return value;
  const decoded = decodeDescription(stripRedundantDescription(value));
  return { ...value, description: decoded.body.join("\n"), format: decoded.format, summary: decoded.summary, tags: decoded.tags, degree: decoded.degree, link: decoded.link };
}

/**
 * The saved entry encodes its structure as leading lines of the description
 * (标签 / 学历 / 链接 / 项目描述). A re-imported resume carries the plain body only,
 * so comparing raw descriptions would never match and the same experience would
 * stack a second copy. Compare the decoded body instead.
 */
function comparableBody(description: string): string {
  const decoded = decodeDescription(description);
  return [decoded.summary, ...decoded.body].filter(Boolean).join("\n")
    .normalize("NFC").trim().replace(/\s+/g, " ").replace(/^[-•·*▪]\s*/gm, "");
}

export function prefillBasics(base: PersonalProfile["basics"], parsed: Pick<PersonalProfile["basics"], "city" | "target" | "summary">): PersonalProfile["basics"] {
  return { ...base, city: base.city || parsed.city, target: base.target || parsed.target, summary: base.summary || parsed.summary };
}
export function summarySupplement(entries: ResumeEntry[], base: PersonalProfile["basics"], parsed: PersonalProfile["basics"]): ResumeEntry[] {
  const parsedSummary = parsed.summary.trim();
  if (!parsedSummary || base.summary.trim() === parsedSummary) return entries;
  const normalized = (value: string) => value.normalize("NFC").replace(/\s+/g, " ").trim();
  if (normalized(base.summary).includes(normalized(parsedSummary))) return entries;
  return [...entries, { id: "resume-summary", title: "职业概况", organization: "", period: "", description: parsedSummary, section: "summary", selected: true }];
}
const normalizedText = (s: string) => s.normalize("NFC").trim().replace(/\s+/g, " ");

/** 逐段判断解析结果是否已经在背景里：用于预览里给每段标「将新增 / 已存在 · 保存时跳过」。
    判定口径与 mergeResume 完全一致，只是把未勾选的段落也一起算进去。 */
export function duplicateEntryIds(base: PersonalProfile, entries: ResumeEntry[]): Set<string> {
  const all = [...base.work, ...base.projects, ...base.learning];
  const ids = new Set<string>();
  for (const value of entries) {
    if (value.section === "summary") {
      if (normalizedText(base.basics.summary).includes(normalizedText(value.description))) ids.add(value.id);
      continue;
    }
    if (value.section === "unassigned") continue;
    const cleaned = cleanedEntry(value);
    const body = [cleaned.summary, cleaned.description].filter(Boolean).join("\n");
    if (all.some((entry) => entry.id === value.id ||
        normalizedText(entry.title) === normalizedText(value.title) &&
        comparableBody(entry.description) === comparableBody(body))) ids.add(value.id);
  }
  return ids;
}

export function mergeResume(base: PersonalProfile, entries: ResumeEntry[], basics: PersonalProfile["basics"]): ResumeMerge {
  const content = structuredClone(base);
  const chosen = entries.filter((entry) => entry.selected);
  let added = 0;
  let duplicates = 0;
  const fail = (error: string): ResumeMerge => ({ content, added, duplicates, error });
  const normalized = normalizedText;
  for (const [field, limit] of [["city", 80], ["target", 160], ["summary", 1200]] as const) {
    if (basics[field].length > limit) return fail("基本信息超出字数限制，请精简后确认。");
  }
  content.basics = { ...basics };
  for (const value of chosen) {
    if (value.section === "unassigned") return fail("请为勾选的待分类内容选择保存位置，或取消勾选。");
    if (!value.description.trim()) return fail("勾选的内容不能为空，请填写或取消勾选。");
    if (value.section === "summary") {
      if (normalized(content.basics.summary).includes(normalized(value.description))) { duplicates++; continue; }
      content.basics.summary = [content.basics.summary, value.description.trim()].filter(Boolean).join("\n\n");
      if (content.basics.summary.length > 1200) return fail("职业概况合计不能超过 1,200 字，请精简或将内容归入相关经历。");
    } else {
      const cleaned = cleanedEntry(value);
      const description = cleaned.description;
      if (!value.title.trim() || value.title.length > 160 || description.length > 2400 || value.organization.length > 160 || value.period.length > 80) return fail("请核对经历名称和字数限制。");
      const list = content[value.section];
      const all = [...content.work, ...content.projects, ...content.learning];
      if (all.some((entry) => entry.id === value.id ||
          normalized(entry.title) === normalized(value.title) &&
          comparableBody(entry.description) === comparableBody(description))) { duplicates++; continue; }
      const { id, title, organization, period } = value;
      list.push({ id, title: title.trim(), organization: organization.trim(), period: period.trim(), description, format: cleaned.format, summary: cleaned.summary, tags: cleaned.tags, degree: cleaned.degree, link: cleaned.link });
    }
    added++;
  }
  if (!added && JSON.stringify(content.basics) === JSON.stringify(base.basics)) return fail(duplicates ? "所选内容已存在，没有需要保存的更改。" : "请勾选要导入的内容或补充基本信息。");
  return { content, added, duplicates, error: null };
}
