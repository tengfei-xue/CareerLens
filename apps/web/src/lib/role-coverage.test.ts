import assert from "node:assert/strict";
import { test } from "node:test";
import { coverageCounts, coverageLabel, requirementCoverage, roleFocusItems } from "./role-coverage.ts";
import type { RoleRequirement, RoleRequirementDecision } from "./roles-api.ts";

const requirement = (line: number, overrides: Partial<RoleRequirement> = {}): RoleRequirement => ({
  line,
  text: `要求 ${line}`,
  status: "not_mentioned",
  profile_entries: [],
  ...overrides,
});
const decision = (line: number, status: RoleRequirementDecision["status"]): RoleRequirementDecision => ({
  requirement_line: line,
  requirement_sha256: "sha-" + line,
  revision: 1,
  is_current: true,
  status,
  detail: null,
  origin: "user_self_report",
});
const skill = (name: string, mentioned: boolean) => ({ name, mentioned });

test("背景完全对得上才算 covered，部分对得上单独归类", () => {
  assert.equal(requirementCoverage(requirement(1, { status: "related_background" }), undefined), "covered");
  assert.equal(requirementCoverage(requirement(1, { status: "related_background", skill_coverage: [skill("React", true)] }), undefined), "covered");
  assert.equal(requirementCoverage(requirement(1, { status: "related_background", skill_coverage: [skill("React", true), skill("Python", false)] }), undefined), "partial");
  assert.equal(requirementCoverage(requirement(1), undefined), "missing");
});

test("用户自己的答复优先于背景匹配结果", () => {
  const related = requirement(1, { status: "related_background" });
  assert.equal(requirementCoverage(related, decision(1, "has_experience")), "covered");
  assert.equal(requirementCoverage(related, decision(1, "no_experience")), "missing");
  assert.equal(requirementCoverage(related, decision(1, "unsure")), "unsure");
  assert.equal(requirementCoverage(requirement(2), decision(2, "has_experience")), "covered");
  // 答复已过期（status 为空）时退回背景匹配结果
  assert.equal(requirementCoverage(related, decision(1, null)), "covered");
});

test("页头统计四类之和等于岗位要求总数", () => {
  const requirements = [
    requirement(1, { status: "related_background", skill_coverage: [skill("React", true), skill("Python", false)] }),
    requirement(2),
    requirement(3, { status: "related_background" }),
    requirement(4, { status: "related_background" }),
    requirement(5),
    requirement(6, { skill_coverage: [skill("Python", false), skill("FastAPI", false)] }),
    requirement(7, { skill_coverage: [skill("PostgreSQL", false)] }),
    requirement(8, { status: "related_background" }),
  ];
  const counts = coverageCounts(requirements, []);
  assert.deepEqual(counts, { covered: 3, partial: 1, unsure: 0, missing: 4 });
  assert.equal(counts.covered + counts.partial + counts.unsure + counts.missing, requirements.length);
});

test("待办条数等于未完全对应的条数，与页头统计同源", () => {
  const requirements = [
    requirement(1, { status: "related_background", skill_coverage: [skill("React", true), skill("Python", false)] }),
    requirement(2),
    requirement(3, { status: "related_background" }),
  ];
  const decisions = [decision(3, "no_experience"), decision(2, "unsure")];
  const counts = coverageCounts(requirements, decisions);
  const focus = roleFocusItems(requirements, decisions);
  assert.equal(focus.length, requirements.length - counts.covered);
  assert.deepEqual(focus, [
    { line: 1, action: "背景里还没提到", detail: "Python" },
    { line: 2, action: "你标为暂不确定，可以再核对" },
    { line: 3, action: "标为暂未做过，可以先练" },
  ]);
});

test("已确认有经历的条目不再出现在待办里", () => {
  const requirements = [requirement(1), requirement(2)];
  assert.deepEqual(roleFocusItems(requirements, [decision(1, "has_experience")]), [
    { line: 2, action: "背景里还没提到" },
  ]);
});

test("技能都提到但没对上具体经历时，不说成背景里没提到", () => {
  const item = requirement(1, { skill_coverage: [skill("React", true)] });
  assert.equal(requirementCoverage(item, undefined), "missing");
  assert.deepEqual(roleFocusItems([item], []), [{ line: 1, action: "还没对上具体经历" }]);
});

test("没有答复记录时按背景判定", () => {
  const requirements = [requirement(1, { status: "related_background" }), requirement(2)];
  assert.deepEqual(coverageCounts(requirements, undefined), { covered: 1, partial: 0, unsure: 0, missing: 1 });
  assert.deepEqual(coverageCounts(requirements, null), { covered: 1, partial: 0, unsure: 0, missing: 1 });
});

test("同一状态在所有页面用同一句说明", () => {
  assert.equal(coverageLabel("covered", null), "经历有对应");
  assert.equal(coverageLabel("covered", "has_experience"), "你确认有相关经历");
  assert.equal(coverageLabel("partial", null), "个人背景只提到一部分");
  assert.equal(coverageLabel("missing", null), "个人背景暂未提及");
  assert.equal(coverageLabel("missing", null, true), "经历里提过，但没对上具体经历");
  assert.equal(coverageLabel("missing", "no_experience"), "你标记为暂未做过");
  assert.equal(coverageLabel("unsure", "unsure"), "你标记为暂不确定");
});
