/* 目标岗位页的展示换算：把「已保存岗位」与「发现岗位」两种真实记录，
   加上各自的背景对照结果，折算成同一份详情视图。
   页面与组件只负责渲染，不在这里发任何请求。 */

import { coverageLabel, requirementCoverage } from "./role-coverage.ts";
import { roleDiscoverySourceName, type JobPostingRecommendation, type RoleRecord, type RoleRequirement } from "./roles-api.ts";
import { matchPercent, requirementHits } from "./role-match.ts";

export type RoleMatchRow = {
  key: string;
  line: number;
  text: string;
  hit: boolean;
  /** 依据来源的短标签：命中时是背景条目名，未命中时是「待补充」。 */
  source: string;
  /** 依据说明：只写对照结果真实能给出的内容。 */
  evidence: string;
};

export type ComparisonState = "loading" | "ready" | "failed" | "unavailable";

export type RoleDetailView = {
  key: string;
  kind: "saved" | "discovery";
  /** 已保存岗位的 id；发现岗位在保存前没有。 */
  roleId: string | null;
  /** 发现岗位的来源链接，用来判断它是否已经在看板里。 */
  sourceUrl: string | null;
  title: string;
  company: string | null;
  city: string | null;
  salary: string | null;
  sourceName: string;
  intro: string;
  tags: string[];
  duties: string[];
  requirements: string[];
  /** 来源没有把职责与要求分开时，整段原文按自然段展示，不硬拆成两栏。 */
  hasSplit: boolean;
  paragraphs: string[];
  matches: RoleMatchRow[];
  hits: number;
  gaps: number;
  score: number | null;
  comparison: ComparisonState;
  comparisonError: string | null;
  updatedAt: string | null;
};

const DUTY_HEADING = /^(岗位职责|工作职责|职责|工作内容|岗位描述|职位描述|你将负责)[：:\s]*$/;
const REQUIREMENT_HEADING = /^(任职要求|岗位要求|职位要求|任职资格|要求|我们希望你)[：:\s]*$/;
const BULLET = /^[•·▪◦\-*＊–—]+|^\d+[.、)）]\s*/;

function cleanLine(value: string): string {
  return value.replace(BULLET, "").trim();
}

function lines(value: string): string[] {
  return value.split(/\r\n|[\n\r]/).map((line) => cleanLine(line)).filter(Boolean);
}

export type JobDescriptionParts = {
  intro: string;
  duties: string[];
  requirements: string[];
  hasSplit: boolean;
  paragraphs: string[];
};

/* 已保存岗位只有一段原文：能认出「职责 / 要求」小标题才分成两栏，
   认不出就整段按自然段展示，不猜哪几句是要求。 */
export function splitJobDescription(description: string): JobDescriptionParts {
  const raw = description.split(/\r\n|[\n\r]/).map((line) => line.trim()).filter(Boolean);
  const intro: string[] = [];
  const duties: string[] = [];
  const requirements: string[] = [];
  let section: "intro" | "duties" | "requirements" = "intro";
  for (const line of raw) {
    if (DUTY_HEADING.test(line)) { section = "duties"; continue; }
    if (REQUIREMENT_HEADING.test(line)) { section = "requirements"; continue; }
    const cleaned = cleanLine(line);
    if (!cleaned) continue;
    if (section === "duties") duties.push(cleaned);
    else if (section === "requirements") requirements.push(cleaned);
    else intro.push(cleaned);
  }
  const hasSplit = duties.length > 0 && requirements.length > 0;
  return {
    intro: intro.join(" "),
    duties,
    requirements,
    hasSplit,
    paragraphs: hasSplit ? [] : [...intro, ...duties, ...requirements],
  };
}

export function matchRows(requirements: readonly RoleRequirement[], keyPrefix: string): RoleMatchRow[] {
  return requirements.map((item) => {
    const hit = requirementHits(item);
    const mentioned = (item.skill_coverage ?? []).filter((skill) => skill.mentioned).map((skill) => skill.name);
    const unmentioned = (item.skill_coverage ?? []).filter((skill) => !skill.mentioned).map((skill) => skill.name);
    const entries = item.profile_entries.map((entry) => entry.title);
    const evidence = [
      coverageLabel(requirementCoverage(item, null), null, mentioned.length > 0),
      entries.length ? `背景里对应：${entries.join("、")}` : "",
      mentioned.length ? `经历里提到：${mentioned.join("、")}` : "",
      unmentioned.length ? `还没提到：${unmentioned.join("、")}` : "",
    ].filter(Boolean).join("；");
    return {
      key: `${keyPrefix}:${item.line}`,
      line: item.line,
      text: item.text,
      hit,
      source: hit && entries.length ? entries.join("、") : "待补充",
      evidence,
    };
  });
}

/* 技术栈胶囊只取对照结果里真实识别出的技能名，不从原文里另猜一套。 */
export function skillTags(requirements: readonly RoleRequirement[], limit = 8): string[] {
  const names: string[] = [];
  for (const item of requirements) {
    for (const skill of item.skill_coverage ?? []) {
      if (!names.includes(skill.name)) names.push(skill.name);
      if (names.length >= limit) return names;
    }
  }
  return names;
}

function summarize(requirements: readonly RoleRequirement[], keyPrefix: string) {
  const matches = matchRows(requirements, keyPrefix);
  const hits = matches.filter((row) => row.hit).length;
  return { matches, hits, gaps: matches.length - hits, score: matchPercent(requirements) };
}

function comparisonFields(
  state: ComparisonState,
  error: string | null,
  requirements: readonly RoleRequirement[],
  keyPrefix: string,
) {
  if (state !== "ready") {
    return { matches: [] as RoleMatchRow[], hits: 0, gaps: 0, score: null, comparison: state, comparisonError: error };
  }
  const summary = summarize(requirements, keyPrefix);
  return { ...summary, comparison: state, comparisonError: null };
}

export function savedRoleView(
  role: RoleRecord,
  comparison: { state: ComparisonState; error: string | null; requirements: readonly RoleRequirement[] },
): RoleDetailView {
  const parts = splitJobDescription(role.description);
  const sourceName = role.discovery_provider
    ? roleDiscoverySourceName(role.discovery_provider)
    : role.source_kind === "user_url" ? "链接解析" : "手动添加";
  return {
    key: role.id,
    kind: "saved",
    roleId: role.id,
    sourceUrl: role.source_url,
    title: role.title,
    company: role.company,
    city: role.location,
    salary: null,
    sourceName,
    intro: parts.intro,
    duties: parts.duties,
    requirements: parts.requirements,
    hasSplit: parts.hasSplit,
    paragraphs: parts.paragraphs,
    updatedAt: role.created_at,
    tags: comparison.state === "ready" ? skillTags(comparison.requirements) : [],
    ...comparisonFields(comparison.state, comparison.error, comparison.requirements, role.id),
  };
}

export function discoveryRoleView(
  item: JobPostingRecommendation,
  comparison: { state: ComparisonState; error: string | null; requirements: readonly RoleRequirement[] },
): RoleDetailView {
  const key = `nowcoder:${item.platform_job_id}`;
  return {
    key,
    kind: "discovery",
    roleId: null,
    sourceUrl: item.source_url,
    title: item.title,
    company: item.company,
    city: item.city,
    salary: item.salary,
    sourceName: roleDiscoverySourceName(item.platform),
    intro: "",
    duties: lines(item.duties),
    requirements: lines(item.requirements),
    hasSplit: true,
    paragraphs: [],
    updatedAt: item.fetched_at,
    tags: comparison.state === "ready" ? skillTags(comparison.requirements) : [],
    ...comparisonFields(comparison.state, comparison.error, comparison.requirements, key),
  };
}

/* 练习标题取自岗位要求原文；后端对练习标题有 240 字上限，超出时截断并标出省略。 */
export function practiceTitle(requirement: string): string {
  const text = requirement.replace(/\s+/g, " ").trim();
  return text.length <= 240 ? text : `${text.slice(0, 239)}…`;
}

/* 招聘站返回的薪酬带站方记号（如「10-25K x14」），原样展示用户读不懂，转成中文表述。 */
export function formatSalary(value: string | null | undefined): string {
  if (!value) return "薪酬未公开";
  return value.replace(/\s*x\s*(\d{1,2})\s*薪?$/i, (_match, count: string) => ` · ${count} 薪`);
}

/* 招聘站会把全国可选地点拼成一行；全部铺开会挤掉岗位名和公司。 */
export function formatCity(value: string | null | undefined): string {
  if (!value) return "城市未注明";
  const parts = value.split(/[/、,，]/).map((part) => part.trim()).filter(Boolean);
  if (parts.length <= 3) return parts.join(" · ");
  return `${parts.slice(0, 3).join(" · ")} 等 ${parts.length} 地`;
}

const MONOGRAM_TONES = [
  "bg-blue-600 text-white",
  "bg-indigo-600 text-white",
  "bg-emerald-600 text-white",
  "bg-amber-600 text-white",
  "bg-slate-700 text-white",
  "bg-rose-600 text-white",
] as const;

/* 公司色块：同一个岗位永远取同一个颜色，列表滚动时不会跳色。 */
export function monogramOf(company: string | null, title: string): { text: string; tone: string } {
  const source = (company ?? title).trim();
  const text = Array.from(source).slice(0, 2).join("").toUpperCase() || "岗";
  let hash = 0;
  for (const character of source) hash = (hash * 31 + character.codePointAt(0)!) % 9973;
  return { text, tone: MONOGRAM_TONES[hash % MONOGRAM_TONES.length]! };
}
