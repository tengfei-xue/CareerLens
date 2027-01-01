/* 目标岗位页的展示换算：把「已保存岗位」与「发现岗位」两种真实记录，
   加上各自的背景对照结果，折算成同一份详情视图。
   页面与组件只负责渲染，不在这里发任何请求。 */

import type { GapSelection } from "./preparation-schedule-api.ts";
import { roleDiscoverySourceName, type JobPostingRecommendation, type RoleRecord, type RoleRequirement } from "./roles-api.ts";
import { isThinSample, matchPercent, rankScore, requirementHits } from "./role-match.ts";

export type RoleMatchRow = {
  selection?: GapSelection;
  key: string;
  line: number;
  text: string;
  hit: boolean;
  /** 依据来源：后端给出的背景条目名，去重后原样展示；没有就为空数组。 */
  sources: string[];
  /** 依据来源对应的背景条目 id，与 sources 一一对应；用来跳到「我的背景」里那一条经历。 */
  sourceIds: string[];
  /** 背景里的具体原文片段；后端没给就不渲染这一行，不拿通用套话顶替。 */
  evidence: string | null;
  /** 后端给这条要求的单条行动建议；没有就不渲染，前端不生成替代文案。 */
  prepSuggestion?: string;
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
  salaryBucket: string | null;
  sourceName: string;
  /** 抬头副信息：批次、截止、更新时间、来源等真实元数据。 */
  meta: RoleMetaItem[];
  intro: string;
  tags: string[];
  /** 列表行第三行左侧：经验 · 学历 · 技术标签；一个都提取不到时为 null。 */
  summary: string | null;
  /** 从 JD 原文提取的经历 / 学历 / 行业 / 规模；来源没有结构化字段，提取不到就是 null。 */
  experience: string | null;
  education: string | null;
  industry: string | null;
  scale: string | null;
  /** 列表行第三行右侧（未保存时）与抬头第三行的发布时间。 */
  updatedLabel: string | null;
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
    const sources: string[] = [];
    const sourceIds: string[] = [];
    for (const entry of item.profile_entries) {
      const title = entry.title.trim();
      if (title && !sources.includes(title)) {
        sources.push(title);
        sourceIds.push(entry.id);
      }
    }
    /* 证据只取后端给出的背景原文片段：没有就留空，页面不渲染这一行。
       「经历有对应」「个人背景暂无提及」这类判断句不是证据，不能拿来充数。 */
    const excerpt = (item.evidence_snippet?.trim() || item.profile_entries
      .map((entry) => entry.excerpt?.trim() ?? "")
      .find((value) => value.length > 0)) ?? null;
    return {
      key: `${keyPrefix}:${item.line}` + (item.requirement_sha256 ? ":" + item.requirement_sha256 : ""),
      selection: item.requirement_sha256 ? {
        role_id: keyPrefix, requirement_line: item.line, requirement_sha256: item.requirement_sha256,
      } : undefined,
      line: item.line,
      text: cleanRequirementText(item.text),
      hit: requirementHits(item),
      sources,
      sourceIds,
      evidence: excerpt,
      /* 后端给的单条行动建议；没有就是 undefined，页面不生成替代文案。 */
      prepSuggestion: item.prep_suggestion?.trim() || undefined,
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

/* 岗位概述：只取「职责 / 要求」小标题之前的真实简介段落。
   来源没有独立简介就返回空串——绝不去截职责或要求的第一条，那只会和下方列表
   重复一遍，还会在句子中间断字。 */
export function introOf(parts: JobDescriptionParts): string {
  if (!parts.hasSplit) return "";
  const source = parts.intro.trim();
  if (!source) return "";
  if (source.length <= 80) return source;
  const cut = source.slice(0, 80);
  return SENTENCE_END.test(cut) ? cut.replace(SENTENCE_END, "") : `${cut}…`;
}

/* 招聘来源没有经验 / 学历 / 行业 / 规模的结构化字段，这里只从 JD 原文里读：
   认得出就显示，认不出就不显示，不编造。 */
export type RoleFacts = {
  experience: string | null;
  education: string | null;
  industry: string | null;
  scale: string | null;
};

const EXPERIENCE_RULES: ReadonlyArray<readonly [RegExp, string]> = [
  [/10\s*年以上|十年以上/, "10年以上"],
  [/5\s*[-~～至]\s*10\s*年/, "5-10年"],
  [/3\s*[-~～至]\s*5\s*年/, "3-5年"],
  [/1\s*[-~～至]\s*3\s*年|一至三年/, "1-3年"],
  [/1\s*年以内|一年以内/, "1年以内"],
  [/经验不限|不限经验/, "经验不限"],
  [/应届/, "应届生"],
  [/在校生|实习/, "在校生"],
];

const EDUCATION_RULES: ReadonlyArray<readonly [RegExp, string]> = [
  [/博士/, "博士"],
  [/硕士|研究生/, "硕士"],
  [/本科|学士/, "本科"],
  [/大专|专科/, "大专"],
  [/高中/, "高中"],
  [/中专|中技/, "中专/中技"],
  [/初中/, "初中及以下"],
];

const SCALE_RULES: ReadonlyArray<readonly [RegExp, string]> = [
  [/10000\s*人以上|万人以上/, "10000人以上"],
  [/1000\s*[-~～至]\s*9999\s*人|1000\s*人以上/, "1000-9999人"],
  [/500\s*[-~～至]\s*999\s*人/, "500-999人"],
  [/100\s*[-~～至]\s*499\s*人/, "100-499人"],
  [/20\s*[-~～至]\s*99\s*人/, "20-99人"],
  [/0\s*[-~～至]\s*20\s*人|20\s*人以下/, "0-20人"],
];

/* 行业只在原文明确写了「行业：xxx」时才认；靠公司名或业务描述猜行业会满屏误报。
   截到换行或下一个字段标记为止，不把「公司规模：…」一起吞进来。 */
const INDUSTRY_MARKER = /(?:所属|公司)?行业[：:]\s*([^\n\r，,。；;、：:]{2,16})/;

/* 多条规则同时命中时取原文里最先出现的那条：「本科及以上学历，硕士优先」要的是本科。 */
function firstMatch(text: string, rules: ReadonlyArray<readonly [RegExp, string]>): string | null {
  let best: { index: number; label: string } | null = null;
  for (const [pattern, label] of rules) {
    const found = pattern.exec(text);
    if (found && (best === null || found.index < best.index)) best = { index: found.index, label };
  }
  return best?.label ?? null;
}

export function roleFacts(text: string): RoleFacts {
  const normalized = text.replace(/\s+/g, " ");
  return {
    experience: firstMatch(normalized, EXPERIENCE_RULES),
    education: firstMatch(normalized, EDUCATION_RULES),
    /* 行业按原文匹配：换行本身就是一个字段的结束，压平空格后会把下一字段粘上来。 */
    industry: INDUSTRY_MARKER.exec(text)?.[1]?.trim() ?? null,
    scale: firstMatch(normalized, SCALE_RULES),
  };
}

/* 列表行第三行左侧：经验 · 学历 · 技术标签。三个都提取不到时返回 null，由行组件给占位文案。 */
export function summaryOf(facts: RoleFacts, tags: readonly string[]): string | null {
  const parts = [facts.experience, facts.education, tags.slice(0, 2).join(" / ")]
    .filter((value): value is string => Boolean(value));
  return parts.length ? parts.join(" · ") : null;
}

/* 纯软素质套话：句子里没有任何技术名词（英文 / 数字关键词）时才整条剔除，
   「熟悉 Java 并具备良好的沟通能力」这类混合要求仍然保留。 */
const SOFT_SKILL_TERMS: readonly string[] = [
  "上进心", "责任心", "团队精神", "团队协作", "团队合作", "善于沟通", "沟通能力", "表达能力",
  "学习适应能力", "自我驱动", "抗压", "积极主动", "吃苦耐劳", "踏实", "性格开朗", "乐观", "敬业",
  "执行力", "协调能力", "亲和力", "服从安排",
];

/* 段落小标题、泛化条目本身不是可练的要求：整条既没有具体技术名词，
   也没有可执行的动作动词，列进「待补重点」只会让人不知道练什么。 */
const NON_ACTIONABLE_TERMS: readonly string[] = [
  "个人素质", "加分项", "公司亮点", "岗位福利", "福利待遇", "工作时间", "工作地点",
  "投递方式", "面试流程", "其他说明", "岗位职责", "任职要求", "职位描述", "岗位描述",
];

const ACTION_VERBS = /负责|参与|熟悉|精通|掌握|理解|了解|具备|具有|能够|使用|开发|设计|实现|维护|优化|搭建|部署|编写|完成|独立|优先|擅长|有.{0,6}经验|学历|专业|以上/;

export function isSoftSkillRequirement(text: string): boolean {
  const normalized = text.replace(/\s+/g, "");
  if (/[A-Za-z0-9]/.test(normalized)) return false;
  if (SOFT_SKILL_TERMS.some((term) => normalized.includes(term))) return true;
  /* 纯中文、又没有任何动作要求的小标题或泛化条目。 */
  if (NON_ACTIONABLE_TERMS.includes(normalized.replace(/[【】（）()：:\s]/g, ""))) return true;
  if (normalized.length <= 16 && !ACTION_VERBS.test(normalized)) return true;
  return false;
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

function summarize(rows: readonly RoleRequirement[], keyPrefix: string) {
  const requirements = rows.filter((item) => !item.constraint && !item.soft_skill);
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
  const facts = roleFacts(`${role.title}\n${role.description}`);
  return {
    key: role.id,
    kind: "saved",
    roleId: role.id,
    sourceUrl: role.source_url,
    title: role.title,
    company: role.company,
    city: role.location,
    salary: null,
    salaryBucket: null,
    sourceName,
    meta: metaItems([["发布", shortDate(role.published_at)]]),
    intro: introOf(parts),
    tags,
    summary: summaryOf(facts, tags),
    experience: facts.experience,
    education: facts.education,
    industry: facts.industry,
    scale: facts.scale,
    updatedLabel: shortDate(role.created_at),
    duties: parts.duties,
    requirements: parts.requirements,
    hasSplit: parts.hasSplit,
    paragraphs: parts.paragraphs,
    updatedAt: role.created_at,
    ...comparisonFields(comparison.state, comparison.error, comparison.requirements, role.id),
  };
}

// Preserve discovery metadata but use the saved JD and its line numbers for practice.
export function asSavedRole(discovery: RoleDetailView, saved: RoleDetailView): RoleDetailView {
  return {
    ...saved,
    key: discovery.key,
    salary: discovery.salary,
    salaryBucket: discovery.salaryBucket,
    meta: discovery.meta,
    experience: saved.experience ?? discovery.experience,
    education: saved.education ?? discovery.education,
    industry: saved.industry ?? discovery.industry,
    scale: saved.scale ?? discovery.scale,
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
  const parsedFacts = roleFacts(`${item.title}\n${text}`);
  const facts = {
    experience: item.experience ?? parsedFacts.experience,
    education: item.education ?? parsedFacts.education,
    industry: item.industry ?? parsedFacts.industry,
    scale: item.company_size ?? parsedFacts.scale,
  };
  return {
    key,
    kind: "discovery",
    roleId: null,
    sourceUrl: item.source_url,
    title: item.title,
    company: item.company,
    city: item.city,
    salary: item.salary,
    salaryBucket: item.salary_bucket ?? null,
    sourceName: roleDiscoverySourceName(item.platform),
    meta: metaItems([
      ["批次", item.career],
      ["截止", shortDate(item.deliver_end)],
    ]),
    intro: item.summary?.trim() ?? "",
    tags,
    summary: summaryOf(facts, tags),
    experience: facts.experience,
    education: facts.education,
    industry: facts.industry,
    scale: facts.scale,
    updatedLabel: shortDate(item.fetched_at),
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
