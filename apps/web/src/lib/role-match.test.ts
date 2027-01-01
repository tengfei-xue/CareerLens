import assert from "node:assert/strict";
import { test } from "node:test";
import {
  cityMatches,
  isThinSample,
  matchPercent,
  matchesFilters,
  parseSalary,
  rankScore,
  salaryMatchesBucket,
  searchMatches,
  textFacetMatches,
} from "./role-match.ts";
import { DEFAULT_FILTERS } from "./role-filter-data.ts";
import {
  asSavedRole,
  discoveryRoleView,
  formatCity,
  formatSalary,
  isSoftSkillRequirement,
  matchRows,
  monogramOf,
  practiceTitle,
  savedRoleView,
  splitJobDescription,
} from "./role-view.ts";
import { boardColumnOf, readBoard, writeBoard, DEFAULT_COLUMN } from "./role-board-store.ts";
import { CITY_GROUPS, CITY_TABS, HOT_CITIES, cityTabLetters } from "./role-city-data.ts";
import { FACET_OPTIONS, INDUSTRY_GROUPS, activeFilterCount, facetTriggerLabel } from "./role-filter-data.ts";

test("匹配度按背景有对应的要求占比计算，没有要求时不编百分比", () => {
  assert.equal(matchPercent([]), null);
  assert.equal(matchPercent([
    { line: 1, text: "Java", status: "related_background", profile_entries: [] },
    { line: 2, text: "Go", status: "not_mentioned", profile_entries: [] },
  ]), 50);
});

test("薪酬原文只在能认出区间或单值时才参与分档", () => {
  assert.deepEqual(parseSalary("10-25K x14"), { low: 10, high: 25 });
  assert.deepEqual(parseSalary("15K"), { low: 15, high: 15 });
  assert.equal(parseSalary("面议"), null);
  assert.equal(parseSalary(null), null);
});

test("薪资分档按区间相交判断，没有薪资的岗位不命中任何档", () => {
  /* 10-25K 同时横跨 5-10K、10-20K、20-50K 三档：分档边界含端点，跨档岗位都会出现。 */
  assert.equal(salaryMatchesBucket("10-25K", "10-20K"), true);
  assert.equal(salaryMatchesBucket("10-25K", "20-50K"), true);
  assert.equal(salaryMatchesBucket("10-25K", "5-10K"), true);
  assert.equal(salaryMatchesBucket("3-5K", "10-20K"), false);
  assert.equal(salaryMatchesBucket("10-25K", "50K以上"), false);
  assert.equal(salaryMatchesBucket(null, "10-20K"), false);
  assert.equal(salaryMatchesBucket(null, "不限"), true);
});

test("没有结构化字段的维度只按 JD 原文关键词命中", () => {
  assert.equal(textFacetMatches("edu", "本科", "本科及以上学历"), true);
  assert.equal(textFacetMatches("edu", "硕士", "本科及以上学历"), false);
  assert.equal(textFacetMatches("industry", "人工智能", "人工智能平台研发"), true);
  assert.equal(textFacetMatches("exp", "在校生", "招收实习生"), true);
  assert.equal(textFacetMatches("exp", "不限", "任何内容"), true);
});

test("城市按整词命中，多值城市串任一命中即可", () => {
  assert.equal(cityMatches("上海/杭州", "杭州"), true);
  assert.equal(cityMatches("上海·浦东", "上海"), true);
  assert.equal(cityMatches("上海", "杭州"), false);
  assert.equal(cityMatches(null, "全国"), true);
  assert.equal(cityMatches(null, "杭州"), false);
});

test("组合筛选同时生效，默认筛选不排除任何岗位", () => {
  const role = { city: "上海", salary: "10-25K", text: "本科及以上学历，负责后端开发" };
  assert.equal(matchesFilters(role, DEFAULT_FILTERS), true);
  assert.equal(matchesFilters(role, { ...DEFAULT_FILTERS, city: "杭州" }), false);
  assert.equal(matchesFilters(role, { ...DEFAULT_FILTERS, edu: "硕士" }), false);
  assert.equal(matchesFilters(role, { ...DEFAULT_FILTERS, salary: "10-20K" }), true);
});

test("结构化岗位字段优先用于筛选，缺失时才回退 JD 原文", () => {
  const role = { city: "上海", salary: "10-25K", text: "负责后端开发", facets: { edu: "本科", industry: "人工智能", scale: "100-499人" } };
  assert.equal(matchesFilters(role, { ...DEFAULT_FILTERS, edu: "本科", industry: "人工智能", scale: "100-499人" }), true);
  assert.equal(matchesFilters(role, { ...DEFAULT_FILTERS, edu: "硕士" }), false);
  assert.equal(matchesFilters({ ...role, facets: { salary: "10-20K" } }, { ...DEFAULT_FILTERS, salary: "10-20K" }), true);
  assert.equal(matchesFilters({ ...role, facets: { edu: "本科" }, text: "要求硕士，招聘实习生" }, { ...DEFAULT_FILTERS, edu: "硕士" }), false);
  assert.equal(matchesFilters({ ...role, facets: { industry: "互联网综合" } }, { ...DEFAULT_FILTERS, industry: "互联网" }), true);
});

test("搜索命中标题、公司与 JD 原文", () => {
  const role = { title: "Java 后端开发", company: "志源科技", text: "熟悉 Spring Boot" };
  assert.equal(searchMatches(role, "spring"), true);
  assert.equal(searchMatches(role, "志源"), true);
  assert.equal(searchMatches(role, "前端"), false);
  assert.equal(searchMatches(role, "  "), true);
});

test("岗位原文认出职责与要求小标题才分成两栏", () => {
  const split = splitJobDescription("公司简介\n岗位职责\n1. 负责接口开发\n任职要求\n1. 本科及以上");
  assert.equal(split.hasSplit, true);
  assert.deepEqual(split.duties, ["负责接口开发"]);
  assert.deepEqual(split.requirements, ["本科及以上"]);
  assert.equal(split.intro, "公司简介");

  const flat = splitJobDescription("负责接口开发\n本科及以上学历");
  assert.equal(flat.hasSplit, false);
  assert.deepEqual(flat.paragraphs, ["负责接口开发", "本科及以上学历"]);
});

test("对照行只给真实依据来源：未命中时没有来源，也没有套话证据", () => {
  const rows = matchRows([
    { line: 1, text: "Java", status: "related_background", profile_entries: [{ id: "a", title: "级数信息实习" }] },
    { line: 2, text: "JVM GC", status: "not_mentioned", profile_entries: [] },
  ], "role");
  assert.equal(rows[0]?.hit, true);
  assert.deepEqual(rows[0]?.sources, ["级数信息实习"]);
  assert.deepEqual(rows[0]?.sourceIds, ["a"]);
  assert.equal(rows[0]?.evidence, null);
  assert.equal(rows[1]?.hit, false);
  assert.deepEqual(rows[1]?.sources, []);
  assert.deepEqual(rows[1]?.sourceIds, []);
  assert.equal(rows[1]?.evidence, null);
});

test("依据来源去重，证据只取后端给出的背景原文片段", () => {
  const rows = matchRows([
    {
      line: 1,
      text: "熟悉 C++ 与 Linux",
      status: "related_background",
      profile_entries: [
        { id: "a", title: "职业概况", excerpt: "使用 Linux 排查线上问题" },
        { id: "b", title: "职业概况" },
        { id: "c", title: "级数信息实习", excerpt: "   " },
      ],
      skill_coverage: [{ name: "Linux", mentioned: true }, { name: "C++", mentioned: false }],
    },
  ], "role");
  assert.deepEqual(rows[0]?.sources, ["职业概况", "级数信息实习"]);
  assert.equal(rows[0]?.evidence, "使用 Linux 排查线上问题");
});

test("展示用的要求文本去掉句尾分号与逗号", () => {
  const rows = matchRows([
    { line: 1, text: "2027届毕业生，本科及以上学历；", status: "not_mentioned", profile_entries: [] },
  ], "role");
  assert.equal(rows[0]?.text, "2027届毕业生，本科及以上学历");
});

test("已保存岗位视图在对照未就绪时不给出命中数与匹配度", () => {
  const role = {
    id: "00000000-0000-0000-0000-000000000001",
    revision: 1,
    title: "Java 开发",
    company: "志源科技",
    location: "上海",
    source_kind: "manual" as const,
    source_url: null,
    description: "岗位职责\n负责接口开发\n任职要求\n本科及以上",
    content_sha256: "a".repeat(64),
    created_at: "2026-12-19T00:00:00Z",
    archived: false,
  };
  const comparison = { state: "ready" as const, error: null, requirements: [
    { line: 1, text: "本科", status: "not_mentioned" as const, constraint: true, profile_entries: [] },
    { line: 2, text: "团队合作", status: "not_mentioned" as const, soft_skill: true, profile_entries: [] },
    { line: 3, text: "Java", status: "related_background" as const, profile_entries: [] },
    { line: 4, text: "Go", status: "not_mentioned" as const, requirement_sha256: "b".repeat(64), profile_entries: [] },
  ] };
  const board = savedRoleView(role, comparison);
  assert.equal(board.score, 50);
  assert.equal(board.gaps, 1);
  const recommendation = { ...board, key: "nowcoder:123", roleId: null, title: "招聘页新标题", salary: "10-20K", kind: "discovery" as const };
  const saved = asSavedRole(recommendation, board);
  assert.equal(saved.salary, recommendation.salary);
  assert.equal(saved.title, role.title);
  assert.equal(saved.matches[1]?.key, role.id + ":4:" + "b".repeat(64));
  assert.deepEqual(saved.matches[1]?.selection, { role_id: role.id, requirement_line: 4, requirement_sha256: "b".repeat(64) });
  assert.equal(saved.score, board.score);
  assert.deepEqual(asSavedRole(recommendation, savedRoleView(role, { ...comparison, state: "loading" })).matches, []);
  const pending = savedRoleView(role, { state: "loading", error: null, requirements: [] });
  assert.equal(pending.score, null);
  assert.equal(pending.hits, 0);
  assert.equal(pending.comparison, "loading");
  assert.equal(pending.salary, null);

  const ready = savedRoleView(role, {
    state: "ready",
    error: null,
    requirements: [
      { line: 1, text: "Java", status: "related_background", profile_entries: [{ id: "a", title: "实习" }], skill_coverage: [{ name: "Java", mentioned: true }] },
      { line: 2, text: "Go", status: "not_mentioned", profile_entries: [] },
    ],
  });
  assert.equal(ready.score, 50);
  assert.equal(ready.hits, 1);
  assert.equal(ready.gaps, 1);
  assert.equal(ready.rank, 2 / 4);
  assert.equal(ready.thinSample, true);
  /* 标签先取对照识别出的技能名，再用 JD 原文补足。 */
  assert.deepEqual(ready.tags, ["Java"]);
  assert.equal(pending.tags.length, 0);
});

test("列表排序用平滑分：1/1 的满分压不过真正对得上多条要求的岗位", () => {
  const hit = (line: number) => ({ line, text: `要求 ${line}`, status: "related_background" as const, profile_entries: [] });
  const gap = (line: number) => ({ line, text: `要求 ${line}`, status: "not_mentioned" as const, profile_entries: [] });
  assert.equal(matchPercent([hit(1)]), 100);
  assert.equal(matchPercent([hit(1), hit(2), hit(3), hit(4), hit(5), gap(6)]), 83);
  assert.ok(rankScore([hit(1)])! < rankScore([hit(1), hit(2), hit(3), hit(4), hit(5), gap(6)])!);
  assert.equal(rankScore([]), null);
  assert.equal(isThinSample([hit(1), gap(2)]), true);
  assert.equal(isThinSample([hit(1), hit(2), gap(3)]), false);
  assert.equal(isThinSample([]), false);
});

test("技术标签只在 JD 原文里找，英文关键词不贴着其他字母数字", () => {
  const view = savedRoleView({
    id: "00000000-0000-0000-0000-000000000002",
    revision: 1,
    title: "2027校招-Java开发工程师",
    company: "志源科技",
    location: "上海",
    source_kind: "manual" as const,
    source_url: null,
    description: "熟悉 Java、Spring Boot、MySQL 与 Redis，理解 JVM 调优；了解 PowerBuilder。",
    content_sha256: "b".repeat(64),
    created_at: "2026-12-19T00:00:00Z",
    archived: false,
  }, { state: "ready", error: null, requirements: [] });
  assert.deepEqual([...view.tags].sort(), ["JVM", "Java", "MySQL", "Redis", "Spring Boot"].sort());
  assert.equal(view.tags.includes("SQL"), false);
  /* 列表行第三行给的是从原文提取的事实（经验 · 学历 · 技术标签），不再写批次摘要。 */
  assert.equal(view.summary, "Java / Spring Boot");
  assert.equal(view.experience, null);
  assert.equal(view.education, null);
  /* 原文没有「职责 / 要求」小标题也没有独立简介：不截第一句当概述。 */
  assert.equal(view.intro, "");
});

test("经验与学历从 JD 原文提取，多条同时命中时取最先出现的那条", () => {
  const view = savedRoleView({
    id: "00000000-0000-0000-0000-000000000003",
    revision: 1,
    title: "Java 后端开发",
    company: "志源科技",
    location: "上海",
    source_kind: "manual" as const,
    source_url: null,
    description: "岗位要求\n1-3年工作经验，本科及以上学历，硕士优先\n行业：计算机软件\n公司规模：100-499人",
    content_sha256: "c".repeat(64),
    created_at: "2026-12-19T00:00:00Z",
    archived: false,
  }, { state: "ready", error: null, requirements: [] });
  assert.equal(view.experience, "1-3年");
  assert.equal(view.education, "本科");
  assert.equal(view.industry, "计算机软件");
  assert.equal(view.scale, "100-499人");
});

test("没有独立简介时不拿核心职责第一条当概述", () => {
  const view = savedRoleView({
    id: "00000000-0000-0000-0000-000000000004",
    revision: 1,
    title: "Java 后端开发",
    company: "志源科技",
    location: "上海",
    source_kind: "manual" as const,
    source_url: null,
    description: "岗位职责\n负责核心交易链路的接口开发与性能优化\n任职要求\n本科及以上学历",
    content_sha256: "d".repeat(64),
    created_at: "2026-12-19T00:00:00Z",
    archived: false,
  }, { state: "ready", error: null, requirements: [] });
  assert.equal(view.intro, "");
  assert.deepEqual(view.duties, ["负责核心交易链路的接口开发与性能优化"]);
});

test("纯软素质套话不算待补重点，带技术名词的要求保留", () => {
  assert.equal(isSoftSkillRequirement("有较强的责任心和团队精神"), true);
  assert.equal(isSoftSkillRequirement("善于沟通，学习适应能力强"), true);
  assert.equal(isSoftSkillRequirement("熟悉 Java 并具备良好的沟通能力"), false);
  assert.equal(isSoftSkillRequirement("本科及以上学历"), false);
  /* 段落小标题与泛化条目没有可练的内容，同样不进待补重点。 */
  assert.equal(isSoftSkillRequirement("个人素质"), true);
  assert.equal(isSoftSkillRequirement("加分项（非必需）"), true);
  assert.equal(isSoftSkillRequirement("【公司亮点】"), true);
  assert.equal(isSoftSkillRequirement("负责核心交易链路开发"), false);
});

test("发现岗位视图按来源原样保留城市与薪酬", () => {
  const view = discoveryRoleView({
    platform: "nowcoder",
    platform_job_id: 1,
    title: "Java 开发",
    company: "志源科技",
    city: "上海/杭州/深圳/广州",
    salary: "10-25K x14",
    requirements: "本科及以上",
    duties: "负责接口开发",
    career: null,
    source_url: "https://www.nowcoder.com/jobs/detail/1",
    fetched_at: "2026-12-19T00:00:00Z",
    deliver_end: null,
    status: "active",
    summary: "负责推荐系统服务研发。", experience: "1-3年", education: "本科", industry: "互联网", company_size: "100-499人",
  }, { state: "unavailable", error: null, requirements: [] });
  assert.equal(view.kind, "discovery");
  assert.equal(view.roleId, null);
  assert.equal(view.comparison, "unavailable");
  assert.equal(formatCity(view.city), "上海 · 杭州 · 深圳 等 4 地");
  assert.equal(formatSalary(view.salary), "10-25K · 14 薪");
  assert.equal(formatSalary(null), "薪酬未公开");
});

test("发现岗位优先展示后端概述与结构化元数据", () => {
  const view = discoveryRoleView({
    platform: "nowcoder", platform_job_id: 2, title: "后端工程师", company: "示例公司",
    city: "上海", salary: "10-20K", requirements: "职责描述", duties: "任职要求",
    career: null, source_url: "https://www.nowcoder.com/jobs/detail/2", fetched_at: "2026-11-15T12:00:00Z",
    deliver_end: null, status: "active", summary: "负责交易后端服务。", experience: "3-5年",
    education: "硕士", industry: "互联网", company_size: "1000-9999人", salary_bucket: "10-20K",
  }, { state: "unavailable", error: null, requirements: [] });
  assert.equal(view.intro, "负责交易后端服务。");
  assert.equal(view.experience, "3-5年");
  assert.equal(view.education, "硕士");
  assert.equal(view.industry, "互联网");
  assert.equal(view.scale, "1000-9999人");
  assert.equal(view.salaryBucket, "10-20K");
});

test("公司色块对同一个公司永远取同一个颜色", () => {
  assert.deepEqual(monogramOf("志源科技", "Java"), monogramOf("志源科技", "Java"));
  assert.equal(monogramOf(null, "Java 开发").text, "JA");
});

test("公司色块缩写先剥掉城市前缀与组织形式后缀", () => {
  assert.equal(monogramOf("北京字节跳动科技有限公司", "Java").text, "字节");
  assert.equal(monogramOf("拼多多集团", "Java").text, "拼多");
  assert.equal(monogramOf("西安华为云计算技术有限公司", "Java").text, "华为");
  assert.equal(monogramOf("上海华为技术有限公司", "Java").text, "华为");
  /* 公司名本身就是一个地名时不能把它当前缀剥掉。 */
  assert.equal(monogramOf("北京银行", "Java").text, "北京");
});

test("练习标题截断到后端上限并标出省略", () => {
  assert.equal(practiceTitle("  熟悉   Java  "), "熟悉 Java");
  const long = "要求".repeat(200);
  assert.equal(practiceTitle(long).length, 240);
  assert.ok(practiceTitle(long).endsWith("…"));
});

test("兼容旧版看板列，缺少记录时默认关注中", () => {
  const store = new Map<string, string>();
  const storage = {
    getItem: (key: string) => store.get(key) ?? null,
    setItem: (key: string, value: string) => { store.set(key, value); },
    removeItem: (key: string) => { store.delete(key); },
  };
  assert.deepEqual(readBoard(storage), {});
  assert.equal(boardColumnOf(readBoard(storage), "role-1"), DEFAULT_COLUMN);
  writeBoard({ "role-1": "准备中" }, storage);
  assert.deepEqual(readBoard(storage), { "role-1": "准备中" });
  store.set("cr.workspace.role-board.v1", JSON.stringify({ "role-2": "不存在的列" }));
  assert.deepEqual(readBoard(storage), {});
});

test("BOSS 7 维字典与城市字典完整且不出现原生选项之外的值", () => {
  assert.deepEqual(FACET_OPTIONS.jobType, ["不限", "全职", "兼职"]);
  assert.equal(FACET_OPTIONS.exp.includes("在校生"), true);
  assert.equal(FACET_OPTIONS.salary.includes("50K以上"), true);
  assert.equal(FACET_OPTIONS.scale.includes("10000人以上"), true);
  assert.equal(INDUSTRY_GROUPS.length, 15);
  assert.equal(INDUSTRY_GROUPS.reduce((total, group) => total + group.items.length, 0), 134);
  assert.equal(HOT_CITIES.length, 15);
  assert.equal(CITY_TABS.length, 6);
  assert.deepEqual(cityTabLetters("hot"), []);
  assert.deepEqual(cityTabLetters("ABCDE"), ["A", "B", "C", "D", "E"]);
  for (const letter of "ABCDEFGHJKLMNPQRSTWXYZ") {
    assert.ok((CITY_GROUPS[letter] ?? []).length > 0, letter);
  }
  assert.equal(activeFilterCount(DEFAULT_FILTERS), 0);
  assert.equal(activeFilterCount({ ...DEFAULT_FILTERS, city: "杭州", edu: "本科" }), 2);
  assert.equal(facetTriggerLabel("exp", "在校生"), "在校生 (实习)");
  assert.equal(facetTriggerLabel("edu", "不限"), "学历要求");
});
