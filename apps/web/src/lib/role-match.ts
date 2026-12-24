/* 目标岗位页的筛选与匹配换算：不发请求，只把已经读到的真实数据折算成
   「匹配度」「薪资分档」「某一维筛选是否命中」。规则集中在这里，便于单独验证。

   字段口径（与后端 schema 的差异如实记录在 role-filter-data.ts）：
   - 城市：岗位记录的 location / 推荐记录的 city，结构化字段。
   - 薪资：推荐记录带 salary 原文（如「10-25K x14」），按 BOSS 分档做区间相交判断；
     已保存岗位没有薪资字段，筛选时视为「未知」，不会命中任何薪资档。
   - 推荐记录的经验、学历、行业、规模优先使用后端结构化字段；
     缺失时才按 JD 原文关键词匹配，不填补不存在的字段。 */

import type { RoleRequirement } from "./roles-api.ts";
import { ANY, FACET_OPTIONS, INDUSTRY_GROUPS, type RoleFacet, type RoleFilters } from "./role-filter-data.ts";

export function requirementHits(item: RoleRequirement): boolean {
  return item.status === "related_background";
}

/* 匹配度 = 背景有对应的要求条数 / 要求总条数；没有可比对的要求时不编一个百分比。 */
export function matchPercent(requirements: readonly RoleRequirement[]): number | null {
  if (!requirements.length) return null;
  const hits = requirements.filter(requirementHits).length;
  return Math.round((hits / requirements.length) * 100);
}

/* 列表排序用：命中率会被 1/1 = 100% 这种小样本刷成满分，排在真正对得上的岗位前面。
   这里取一个平滑后的下界（命中数 + 1）/（要求数 + 2），样本越少越靠近中位，
   展示用的匹配度仍然由 matchPercent 原样给出，两者不互相覆盖。 */
export function rankScore(requirements: readonly RoleRequirement[]): number | null {
  if (!requirements.length) return null;
  const hits = requirements.filter(requirementHits).length;
  return (hits + 1) / (requirements.length + 2);
}

/* 要求条数太少时，匹配度只能说明「样本少」，不能说明更匹配。 */
export const THIN_SAMPLE_SIZE = 3;

export function isThinSample(requirements: readonly RoleRequirement[]): boolean {
  return requirements.length > 0 && requirements.length < THIN_SAMPLE_SIZE;
}

export function scorePillClass(score: number): string {
  if (score >= 85) return "bg-emerald-50 text-emerald-700 ring-emerald-600/15";
  if (score >= 78) return "bg-blue-50 text-[#0052cc] ring-blue-500/15";
  return "bg-amber-50 text-amber-700 ring-amber-600/15";
}

const SALARY_RANGE = /(\d+(?:\.\d+)?)\s*[-~～至]\s*(\d+(?:\.\d+)?)\s*[kK]/;
const SALARY_SINGLE = /(\d+(?:\.\d+)?)\s*[kK]/;

export type SalaryRange = { low: number; high: number };

/* 招聘站薪酬原文千奇百怪（`10-25K x14`、`15K`、`20-30K·14薪`）。
   只认「低-高 K」与「单值 K」两种写法，其余一律视为未知，不猜。 */
export function parseSalary(salary: string | null | undefined): SalaryRange | null {
  if (!salary) return null;
  const text = salary.replace(/\s+/g, "");
  const range = SALARY_RANGE.exec(text);
  if (range) {
    const low = Number(range[1]);
    const high = Number(range[2]);
    if (!Number.isFinite(low) || !Number.isFinite(high) || high < low) return null;
    return { low, high };
  }
  const single = SALARY_SINGLE.exec(text);
  if (single) {
    const value = Number(single[1]);
    if (!Number.isFinite(value)) return null;
    return { low: value, high: value };
  }
  return null;
}

const SALARY_BUCKETS: Record<string, { low: number; high: number }> = {
  "3K以下": { low: 0, high: 3 },
  "3-5K": { low: 3, high: 5 },
  "5-10K": { low: 5, high: 10 },
  "10-20K": { low: 10, high: 20 },
  "20-50K": { low: 20, high: 50 },
  "50K以上": { low: 50, high: Number.POSITIVE_INFINITY },
};

/* 分档按「区间相交」判断：10-25K 同时落在 10-20K 与 20-50K 两档。 */
export function salaryMatchesBucket(salary: string | null | undefined, bucket: string): boolean {
  if (bucket === ANY) return true;
  const bounds = SALARY_BUCKETS[bucket];
  const range = parseSalary(salary);
  if (!bounds || !range) return false;
  return range.low <= bounds.high && range.high >= bounds.low;
}

/* 没有结构化字段的维度：只在 JD 原文里找对应关键词。
   命中与否都只是文本证据，界面必须写明这一点。 */
const TEXT_PATTERNS: Record<Exclude<RoleFacet, "industry" | "salary">, Record<string, RegExp>> = {
  jobType: {
    全职: /全职/,
    兼职: /兼职|实习|在校/,
  },
  exp: {
    在校生: /在校生|实习生|实习/,
    应届生: /应届/,
    经验不限: /经验不限|不限经验/,
    "1年以内": /1年以内|一年以内/,
    "1-3年": /1[-~～至]3年|一至三年/,
    "3-5年": /3[-~～至]5年/,
    "5-10年": /5[-~～至]10年/,
    "10年以上": /10年以上|十年以上/,
  },
  edu: {
    初中及以下: /初中/,
    "中专/中技": /中专|中技/,
    高中: /高中/,
    大专: /大专|专科/,
    本科: /本科/,
    硕士: /硕士|研究生/,
    博士: /博士/,
  },
  scale: {
    "0-20人": /0[-~～至]20人/,
    "20-99人": /20[-~～至]99人/,
    "100-499人": /100[-~～至]499人/,
    "500-999人": /500[-~～至]999人/,
    "1000-9999人": /1000[-~～至]9999人|1000人以上/,
    "10000人以上": /10000人以上|万人以上/,
  },
};

export function textFacetMatches(facet: RoleFacet, value: string, text: string): boolean {
  if (value === ANY) return true;
  if (facet === "industry") return text.includes(value);
  if (facet === "salary") return true;
  const pattern = TEXT_PATTERNS[facet][value];
  return pattern ? pattern.test(text) : false;
}

export type FilterableRole = {
  city: string | null;
  salary: string | null;
  text: string;
  facets?: Partial<Record<RoleFacet, string>>;
};

/* 城市命中按整词比对：推荐记录的 city 是「上海/杭州」这样的多值串，
   已保存岗位的 location 可能带区名（上海·浦东），任一命中即可。 */
export function cityMatches(city: string | null, wanted: string): boolean {
  if (wanted === "全国") return true;
  if (!city) return false;
  return city.split(/[/、,，·\s]/).map((part) => part.trim()).filter(Boolean)
    .some((part) => part === wanted || part.startsWith(wanted));
}

const INDUSTRY_ALIASES: Record<string, readonly string[]> = {
  "电子商务": ["电商"],
  "互联网": ["互联网综合"],
  "文化艺术/娱乐": ["文娱内容"],
  "在线教育": ["教育"],
  "汽车研发/制造": ["汽车制造业"],
};

function structuredFacetMatches(facet: RoleFacet, actual: string, wanted: string): boolean {
  if (facet !== "industry") return actual === wanted;
  const value = actual.trim();
  return value === wanted
    || value.includes(wanted)
    || wanted.includes(value)
    || (INDUSTRY_ALIASES[wanted] ?? []).includes(value);
}

export function matchesFilters(role: FilterableRole, filters: RoleFilters): boolean {
  if (!cityMatches(role.city, filters.city)) return false;
  if (filters.salary !== ANY) {
    const structured = role.facets?.salary;
    if (structured ? structured !== filters.salary : !salaryMatchesBucket(role.salary, filters.salary)) return false;
  }
  const haystack = role.text;
  return (["jobType", "exp", "edu", "industry", "scale"] as const).every((facet) => {
    if (filters[facet] === ANY) return true;
    const structured = role.facets?.[facet];
    return structured
      ? structuredFacetMatches(facet, structured, filters[facet])
      : textFacetMatches(facet, filters[facet], haystack);
  });
}

const ALL_FACETS: readonly RoleFacet[] = ["jobType", "salary", "exp", "edu", "industry", "scale"];

/* 当前岗位数据里某一维是否真有可筛选依据：来源给了结构化字段，或 JD 原文能命中至少一个选项。
   没有依据的维度（例如牛客推荐没有公司行业/规模）选了也只会得到 0 条，界面必须禁用而不是让用户白筛。 */
export function facetCoverage(roles: readonly FilterableRole[]): Record<RoleFacet, boolean> {
  const optionsOf = (facet: RoleFacet): readonly string[] =>
    facet === "industry"
      ? INDUSTRY_GROUPS.flatMap((group) => group.items)
      : facet === "salary"
        ? FACET_OPTIONS.salary.filter((option) => option !== ANY)
        : FACET_OPTIONS[facet].filter((option) => option !== ANY);
  return Object.fromEntries(ALL_FACETS.map((facet) => {
    const structured = roles.some((role) => Boolean(role.facets?.[facet]));
    const textual = optionsOf(facet).some((option) =>
      roles.some((role) => facet === "salary"
        ? salaryMatchesBucket(role.salary, option)
        : textFacetMatches(facet, option, role.text)));
    return [facet, structured || textual];
  })) as Record<RoleFacet, boolean>;
}

export function searchMatches(role: { title: string; company: string | null; text: string }, query: string): boolean {
  const needle = query.trim().toLocaleLowerCase();
  if (!needle) return true;
  return `${role.title} ${role.company ?? ""} ${role.text}`.toLocaleLowerCase().includes(needle);
}
