/* 目标岗位页的展示换算：把「已保存岗位」与「发现岗位」两种真实记录，
   加上各自的背景对照结果，折算成同一份详情视图。
   页面与组件只负责渲染，不在这里发任何请求。 */

import { coverageLabel, requirementCoverage } from "./role-coverage.ts";
import { roleDiscoverySourceName, type JobPostingRecommendation, type RoleRecord, type RoleRequirement } from "./roles-api.ts";
import { isThinSample, matchPercent, rankScore, requirementHits } from "./role-match.ts";

export type RoleMatchRow = {
  key: string;
  line: number;
  text: string;
  hit: boolean;
  /** 依据来源的短标签：命中时是背景条目名，未命中时是「待补充」。 */
  source: string;
  /** 依据说明：一句判断，不重复底行的依据来源。 */
  evidence: string;
};

export type ComparisonState = "loading" | "ready" | "failed" | "unavailable";

/** 抬头副信息的一格：来源有真实字段才出现，没有就不渲染。 */
export type RoleMetaItem = { label: string; value: string };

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
  /** 抬头副信息：批次、截止、更新时间、来源等真实元数据。 */
  meta: RoleMetaItem[];
  intro: string;
  tags: string[];
  /** 列表行第三行用的关键信息摘要；没有可提取内容时为 null。 */
  summary: string | null;
  duties: string[];
  requirements: string[];
  /** 来源没有把职责与要求分开时，整段原文按自然段展示，不硬拆成两栏。 */
  hasSplit: boolean;
  paragraphs: string[];
  matches: RoleMatchRow[];
  hits: number;
  gaps: number;
  score: number | null;
  /** 列表排序用的平滑分：样本越少越不会被当成满分。 */
  rank: number | null;
  /** 要求条数少于 3 条，匹配度只能说明样本少。 */
  thinSample: boolean;
  comparison: ComparisonState;
  comparisonError: string | null;
  updatedAt: string | null;
};

const DUTY_HEADING = /^(岗位职责|工作职责|职责|工作内容|岗位描述|职位描述|你将负责)[：:\s]*$/;
const REQUIREMENT_HEADING = /^(任职要求|岗位要求|职位要求|任职资格|要求|我们希望你)[：:\s]*$/;
const BULLET = /^[•·▪◦\-*＊–—]+|^\d+[.、)）]\s*/;
const SENTENCE_END = /[。！？；;]\s*$/;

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
    /* 正文只留判断，背景条目名交给底行的「依据来源」展示，不在这里再粘一遍。 */
    const judgment = coverageLabel(requirementCoverage(item, null), null, mentioned.length > 0);
    const evidence = unmentioned.length
      ? `${judgment}：尚未体现 ${unmentioned.join("、")}`
      : judgment;
    return {
      key: `${keyPrefix}:${item.line}`,
      line: item.line,
      text: cleanRequirementText(item.text),
      hit,
      source: hit && entries.length ? entries.join("、") : "待补充",
      evidence,
    };
  });
}

/* JD 正文里常见的技术关键词：只在原文里找，找不到就不给标签，不编造。
   顺序即标签顺序：主语言在前，框架与中间件在后。 */
const TECH_KEYWORDS: readonly string[] = [
  "Java", "Go", "Golang", "Python", "C++", "C#", "TypeScript", "JavaScript", "Node.js", "Rust",
  "Spring Boot", "Spring Cloud", "Spring MVC", "Spring", "MyBatis", "Dubbo", "Netty", "gRPC",
  "MySQL", "PostgreSQL", "Oracle", "SQL", "Redis", "MongoDB", "Elasticsearch", "Kafka", "RocketMQ",
  "RabbitMQ", "Docker", "Kubernetes", "K8s", "Linux", "Git", "Maven", "Nginx", "Prometheus",
  "FastAPI", "Django", "React", "Vue", "PyTorch", "TensorFlow", "LangChain", "LLM", "Agent",
  "Hadoop", "Spark", "Flink", "JVM", "微服务", "分布式", "高并发", "多线程", "数据结构", "算法",
];

function escapeRegExp(value: string): string {
  return value.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
}

/* 纯中文关键词不设词边界（中文之间本来就没有空格），英文关键词要求不贴着其他字母数字，
   避免在 PowerBuilder 这类词里误命中 SQL。 */
function keywordPattern(keyword: string): RegExp {
  if (/[\u4e00-\u9fa5]/.test(keyword)) return new RegExp(escapeRegExp(keyword));
  return new RegExp(`(?<![A-Za-z0-9])${escapeRegExp(keyword)}(?![A-Za-z0-9])`, "i");
}

const KEYWORD_PATTERNS = TECH_KEYWORDS.map((keyword) => ({ keyword, pattern: keywordPattern(keyword) }));

/* 技术栈胶囊：先取对照结果里真实识别出的技能名，再用 JD 原文补足到最多 6 个。
   原文里一个关键词都没有时不硬凑，标签可以为空。
   同时命中「Spring Boot」和「Spring」时只留更具体的长词，不重复挂一个「Spring」。 */
export function skillTags(requirements: readonly RoleRequirement[], text: string, limit = 6): string[] {
  const names: string[] = [];
  const has = (name: string) => names.some((existing) => existing.toLowerCase() === name.toLowerCase());
  /* 对照结果里的技能名大小写不统一（mysql / MySQL），统一成关键词表里的写法。 */
  const canonical = (name: string) =>
    TECH_KEYWORDS.find((keyword) => keyword.toLowerCase() === name.toLowerCase()) ?? name;
  for (const item of requirements) {
    for (const skill of item.skill_coverage ?? []) {
      if (!has(skill.name)) names.push(canonical(skill.name));
      if (names.length >= limit) return names;
    }
  }
  const matched = KEYWORD_PATTERNS.filter(({ pattern }) => pattern.test(text)).map(({ keyword }) => keyword);
  for (const keyword of matched) {
    if (names.length >= limit) break;
    const covered = [...names, ...matched].some((other) => other !== keyword && keywordPattern(keyword).test(other));
    if (!covered && !has(keyword)) names.push(keyword);
  }
  return names;
}

/* 岗位/业务概述：来源有独立简介就用简介，没有就截 JD 首句；统一压到 80 字以内，
   只当 1~2 行概述用，不把整段 JD 搬上来。
   「岗位职责 / 任职要求」这类小标题本身不是概述，跳过去取第一条正文。 */
export function introOf(parts: JobDescriptionParts, fallback: string): string {
  const source = parts.intro
    || parts.paragraphs[0]
    || parts.duties[0]
    || parts.requirements[0]
    || (lines(fallback)[0] ?? "");
  if (source.length <= 80) return source;
  const cut = source.slice(0, 80);
  return SENTENCE_END.test(cut) ? cut.replace(SENTENCE_END, "") : `${cut}…`;
}

/* 列表行第三行的关键信息摘要：批次 + 技术关键词，扫一眼就知道这行值不值得点开。 */
export function summaryOf(title: string, tags: readonly string[], text: string): string | null {
  /* 批次年份有几种写法（2027届 / 2027校招 / 2027届秋招），统一折成「2027届校招」。 */
  const batch = /(\d{4})\s*(?:届|校招|秋招|春招|实习)/.exec(title)?.[1];
  const season = /秋招|春招|校招|实习|社招/.exec(title)?.[0];
  const head = batch ? `${batch}届${season && season !== "社招" ? season : ""}` : (season ?? "");
  const tech = tags.slice(0, 2).join(" / ");
  const summary = [head, tech].filter(Boolean).join(" · ");
  if (summary) return summary;
  const first = lines(text)[0];
  if (!first) return null;
  return first.length > 40 ? `${first.slice(0, 40)}…` : first;
}

/* 抬头副信息：只渲染来源真实给出的字段。 */
function metaItems(fields: Array<[string, string | null | undefined]>): RoleMetaItem[] {
  const items: RoleMetaItem[] = [];
  for (const [label, value] of fields) {
    if (typeof value !== "string") continue;
    const text = value.trim();
    if (text) items.push({ label, value: text });
  }
  return items;
}

function shortDate(value: string | null | undefined): string | null {
  if (!value) return null;
  const time = Date.parse(value);
  if (!Number.isFinite(time)) return null;
  const date = new Date(time);
  const monthDay = date.toLocaleDateString("zh-CN", { month: "long", day: "numeric" });
  /* 跨年份的日期（投递截止、发布日期）必须带年份，否则「4月30日」看不出是明年。 */
  return date.getFullYear() === new Date().getFullYear() ? monthDay : `${date.getFullYear()}年${monthDay}`;
}

function summarize(requirements: readonly RoleRequirement[], keyPrefix: string) {
  const matches = matchRows(requirements, keyPrefix);
  const hits = matches.filter((row) => row.hit).length;
  return {
    matches,
    hits,
    gaps: matches.length - hits,
    score: matchPercent(requirements),
    rank: rankScore(requirements),
    thinSample: isThinSample(requirements),
  };
}

function comparisonFields(
  state: ComparisonState,
  error: string | null,
  requirements: readonly RoleRequirement[],
  keyPrefix: string,
) {
  if (state !== "ready") {
    return {
      matches: [] as RoleMatchRow[],
      hits: 0,
      gaps: 0,
      score: null,
      rank: null,
      thinSample: false,
      comparison: state,
      comparisonError: error,
    };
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
  const tags = skillTags(comparison.state === "ready" ? comparison.requirements : [], role.description);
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
    meta: metaItems([
      ["来源", sourceName],
      ["更新", shortDate(role.created_at)],
      ["发布", shortDate(role.published_at)],
    ]),
    intro: introOf(parts, role.description),
    tags,
    summary: summaryOf(role.title, tags, role.description),
    duties: parts.duties,
    requirements: parts.requirements,
    hasSplit: parts.hasSplit,
    paragraphs: parts.paragraphs,
    updatedAt: role.created_at,
    ...comparisonFields(comparison.state, comparison.error, comparison.requirements, role.id),
  };
}

export function discoveryRoleView(
  item: JobPostingRecommendation,
  comparison: { state: ComparisonState; error: string | null; requirements: readonly RoleRequirement[] },
): RoleDetailView {
  const key = `nowcoder:${item.platform_job_id}`;
  const text = `${item.duties}\n${item.requirements}`;
  const parts = splitJobDescription(item.duties || item.requirements);
  const tags = skillTags(comparison.state === "ready" ? comparison.requirements : [], text);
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
    meta: metaItems([
      ["来源", roleDiscoverySourceName(item.platform)],
      ["批次", item.career],
      ["截止", shortDate(item.deliver_end)],
      ["更新", shortDate(item.fetched_at)],
    ]),
    intro: introOf(parts, text),
    tags,
    summary: summaryOf(item.title, tags, text),
    duties: lines(item.duties),
    requirements: lines(item.requirements),
    hasSplit: true,
    paragraphs: [],
    updatedAt: item.fetched_at,
    ...comparisonFields(comparison.state, comparison.error, comparison.requirements, key),
  };
}

/* 练习标题取自岗位要求原文；后端对练习标题有 240 字上限，超出时截断并标出省略。 */
export function practiceTitle(requirement: string): string {
  const text = requirement.replace(/\s+/g, " ").trim();
  return text.length <= 240 ? text : `${text.slice(0, 239)}…`;
}

/* 展示用的要求文本：来源常把分号、逗号留在句尾，摘出来单独展示时去掉。 */
export function cleanRequirementText(requirement: string): string {
  return requirement.replace(/\s+/g, " ").replace(/[；;，,、]+$/u, "").trim();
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

/* 公司名里常见的地域前缀与组织形式后缀：色块缩写前先剥掉，
   否则「北京字节跳动」会缩成「北京」、「拼多多集团」会缩成「拼多」。
   只有剥掉前缀后还剩得下 3 个字以上才剥，避免把「北京银行」这类名字缩成「银行」。 */
const CITY_PREFIX = /^(北京|上海|广州|深圳|杭州|成都|南京|武汉|西安|苏州|重庆|天津|长沙|郑州|合肥|无锡|宁波|厦门|青岛|大连|珠海|济南|福州|南昌|昆明|贵阳|沈阳|哈尔滨|长春|石家庄|太原|兰州|乌鲁木齐|呼和浩特|银川|西宁|拉萨|海口|三亚|香港|澳门|台北)/;
const COMPANY_SUFFIX = /(股份有限公司|有限责任公司|有限公司|集团公司|集团|科技|软件|信息技术|网络技术|网络科技|技术|数字科技|信息科技|电子科技|智能科技|科技发展|发展|控股)+$/;

function monogramSource(company: string): string {
  const name = company.trim();
  const stripped = name.replace(CITY_PREFIX, "").trim();
  const base = stripped.length >= 3 ? stripped : name;
  const core = base.replace(COMPANY_SUFFIX, "").trim();
  return core.length >= 2 ? core : base;
}

/* 公司色块：同一个岗位永远取同一个颜色，列表滚动时不会跳色。 */
export function monogramOf(company: string | null, title: string): { text: string; tone: string } {
  const source = company ? monogramSource(company) : title.trim();
  const text = Array.from(source).slice(0, 2).join("").toUpperCase() || "岗";
  let hash = 0;
  for (const character of source) hash = (hash * 31 + character.codePointAt(0)!) % 9973;
  return { text, tone: MONOGRAM_TONES[hash % MONOGRAM_TONES.length]! };
}
