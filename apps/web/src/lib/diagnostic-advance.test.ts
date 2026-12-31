import assert from "node:assert/strict";
import test from "node:test";
import { actionInstruction, diagnosticConclusion, diagnosticJobId, diagnosticOutcomeLabel, evidenceAnchorHref, groupActions, groupAssessments, preparationHref, remainingTransitions, requirementMetaLabel, requirementsWithoutAction, reviewChanges, reviewCounts, uniqueUnknowns } from "./diagnostic-advance.ts";

test("分析结论不把「都评估过」说成「经历都覆盖」", () => {
  assert.equal(diagnosticOutcomeLabel("complete", 0), "已逐条评估完成");
  assert.equal(diagnosticOutcomeLabel("partial", 2), "有 2 项要求未评估");
  assert.equal(diagnosticOutcomeLabel("partial", 0), "部分要求未评估");
  assert.equal(diagnosticOutcomeLabel("blocked", 3), "无法安全完成分析");
});

test("要求标签不重复同一件事，也不显示系统没判断出来的内容", () => {
  assert.equal(requirementMetaLabel("skill", "required"), "技能 · 必需");
  assert.equal(requirementMetaLabel("responsibility", "responsibility"), "职责要求");
  assert.equal(requirementMetaLabel("constraint", "constraint"), "岗位条件");
  assert.equal(requirementMetaLabel("experience", "preferred"), "经验 · 优先考虑");
  assert.equal(requirementMetaLabel("skill", "unspecified"), "");
  assert.equal(requirementMetaLabel("skill", "mystery"), "");
  assert.equal(requirementMetaLabel("mystery", "required"), "必需");
});

test("a draft session advances to a result in one user action", () => {
  assert.deepEqual(remainingTransitions("draft"), ["reviewed", "confirmed", "execute"]);
  assert.deepEqual(remainingTransitions("reviewed"), ["confirmed", "execute"]);
  assert.deepEqual(remainingTransitions("confirmed"), ["execute"]);
  assert.deepEqual(remainingTransitions("executed"), []);
});

test("no state is skipped while collapsing the clicks", () => {
  for (const state of ["draft", "reviewed", "confirmed"] as const) {
    const order = ["reviewed", "confirmed", "execute"] as const;
    const remaining = remainingTransitions(state);
    assert.deepEqual(remaining, order.slice(order.indexOf(remaining[0]!)));
  }
});

test("review edits become the change body the API expects", () => {
  const changes = reviewChanges({
    "req-1": { normalized_text: "熟悉 React", category: "skill", priority: "required", decision: "accepted" },
    "req-2": { decision: "excluded" },
    "req-3": { decision: "excluded", exclusion_reason: "与岗位无关" },
  });
  assert.deepEqual(changes["req-1"], { normalized_text: "熟悉 React", category: "skill", priority: "required",
    decision: "accepted", exclusion_reason: null });
  assert.deepEqual(changes["req-2"], { decision: "excluded", exclusion_reason: "用户审阅后排除该项" });
  assert.deepEqual(changes["req-3"], { decision: "excluded", exclusion_reason: "与岗位无关" });
});

test("untouched requirements produce no change", () => {
  assert.deepEqual(reviewChanges({}), {});
  assert.deepEqual(reviewChanges({ "req-1": {} }), { "req-1": {} });
});
test("a saved role keeps its id so the same role reuses one analysis record", () => {
  assert.equal(diagnosticJobId("1015dcae-e1fd-477c-ae76-5db7cd99db96"), "1015dcae-e1fd-477c-ae76-5db7cd99db96");
  const generated = diagnosticJobId(null);
  assert.match(generated, /^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/);
});

test("continuing to preparation carries the role the analysis came from", () => {
  assert.equal(preparationHref("1015dcae-e1fd-477c-ae76-5db7cd99db96"),
    "/research/new?roleId=1015dcae-e1fd-477c-ae76-5db7cd99db96");
  assert.equal(preparationHref(null), "/research/new");
});

const ASSESSMENTS = [
  { requirement_id: "req-1", personal_evidence_ids: ["pf-1", "pf-2"] },
  { requirement_id: "req-2", personal_evidence_ids: [] },
  { requirement_id: "req-5", personal_evidence_ids: ["pf-1", "pf-2"] },
];

test("an action links to the requirement it targets, so its title stays in view", () => {
  assert.equal(evidenceAnchorHref(["req-5"], "pf-1", ASSESSMENTS), "#req-5");
  assert.equal(evidenceAnchorHref(["req-1"], "pf-2", ASSESSMENTS), "#req-1");
});

test("an action whose own requirement does not cite the experience falls back to one that does", () => {
  assert.equal(evidenceAnchorHref(["req-2"], "pf-1", ASSESSMENTS), "#req-1");
});

test("an experience no requirement cites gets no link", () => {
  assert.equal(evidenceAnchorHref(["req-2"], "pf-3", ASSESSMENTS), null);
  assert.equal(evidenceAnchorHref([], "pf-1", []), null);
});

const NO_EVIDENCE = {
  requirement_id: "req-2", relation: "no_relevant_fact", support_level: "absent",
  explanation: "个人经历里没有可确认的相关材料，这里只能记为材料不足，不能据此判断你不具备该能力。",
  unknowns: ["你实际做到什么程度、负责范围和结果，目前还无法确定。"],
};
const UNCLEAR = {
  requirement_id: "req-5", relation: "unclear_user_claim", support_level: "insufficient",
  explanation: "现有描述还看不出你实际做到什么程度，这项要求的支持情况暂时无法判断。",
  unknowns: ["你实际做到什么程度、负责范围和结果，目前还无法确定。"],
};

test("同一判定类别的要求归成一组，先看需要用户处理的那一类", () => {
  const groups = groupAssessments([NO_EVIDENCE, { ...UNCLEAR, requirement_id: "req-3" }, { ...NO_EVIDENCE, requirement_id: "req-4" }, { ...NO_EVIDENCE, requirement_id: "req-6" }]);
  assert.deepEqual(groups.map((group) => [group.relation, group.items.length]), [["unclear_user_claim", 1], ["no_relevant_fact", 3]]);
  assert.deepEqual(groupAssessments([]), []);
});

test("后端逐条重复的同一句「待确认」只保留一次", () => {
  assert.deepEqual(uniqueUnknowns([NO_EVIDENCE, UNCLEAR, { ...NO_EVIDENCE, requirement_id: "req-9" }]), ["你实际做到什么程度、负责范围和结果，目前还无法确定。"]);
  assert.deepEqual(uniqueUnknowns([]), []);
});

test("结论说清这次分析得出了什么，而不是只说「已完成」", () => {
  assert.equal(
    diagnosticConclusion({ assessed: 7, unassessed: 0, byRelation: { no_relevant_fact: 6, unclear_user_claim: 1 } }),
    "7 项要求里，1 项有相关经历，但看不出做到了什么程度；6 项在你的经历里没有找到可确认的材料。",
  );
  assert.equal(
    diagnosticConclusion({ assessed: 3, unassessed: 1, byRelation: { direct_practice_claim: 2, learning_or_exposure_only: 1 } }),
    "3 项要求里，1 项只有学习或接触记录；2 项有直接相关的实践描述（自述，未经核实）。另有 1 项要求没有完成评估。",
  );
  assert.equal(diagnosticConclusion({ assessed: 2, unassessed: 0, byRelation: { direct_practice_claim: 2 } }), "2 项要求里，2 项有直接相关的实践描述（自述，未经核实）。");
  assert.equal(diagnosticConclusion({ assessed: 0, unassessed: 3, byRelation: {} }), "有 3 项要求没有完成评估，这次给不出结论。");
  assert.equal(diagnosticConclusion({ assessed: 0, unassessed: 0, byRelation: {} }), "");
});

test("行动正文不再重复标题里已经写过的要求原文", () => {
  assert.equal(
    actionInstruction("req-2「参与接口设计与数据模型设计，保障数据准确性。」：先确认是否有相关经历；若有，补充项目、个人职责和结果；若没有，就标记为待确认。"),
    "先确认是否有相关经历；若有，补充项目、个人职责和结果；若没有，就标记为待确认。",
  );
  assert.equal(
    actionInstruction("针对 req-5「熟悉 React、TypeScript，具备良好的前端工程化基础。」，完成可展示的最小实践，记录个人决策、结果和边界。"),
    "针对 这条要求，完成可展示的最小实践，记录个人决策、结果和边界。",
  );
  assert.equal(actionInstruction("请向招聘方确认 req-1「……」的实际职责与验收标准。"), "请向招聘方确认 这条要求的实际职责与验收标准。");
  assert.equal(actionInstruction("补充使用场景、个人负责部分、规模或结果。"), "补充使用场景、个人负责部分、规模或结果。");
});

test("同类行动合并成一步，说明相同的只写一次", () => {
  const groups = groupActions([
    { action_id: "action-req-2", action_type: "collect_personal_evidence", target_requirement_ids: ["req-2"], action: "req-2「A」：先确认是否有相关经历；若有，补充项目、个人职责和结果；若没有，就标记为待确认。", completion_evidence: "新增一条与这项岗位要求直接相关、可回看的个人经历或澄清记录。" },
    { action_id: "action-req-3", action_type: "collect_personal_evidence", target_requirement_ids: ["req-3"], action: "req-3「C」：先确认是否有相关经历；若有，补充项目、个人职责和结果；若没有，就标记为待确认。", completion_evidence: "新增一条与这项岗位要求直接相关、可回看的个人经历或澄清记录。" },
    { action_id: "action-req-5", action_type: "collect_personal_evidence", target_requirement_ids: ["req-5"], action: "req-5「B」：补充使用场景、个人负责部分、规模或结果，帮助判断材料能否支持该要求。", completion_evidence: "新增一条与这项岗位要求直接相关、可回看的个人经历或澄清记录。" },
  ]);
  assert.equal(groups.length, 1);
  assert.deepEqual(groups[0]!.steps.map((step) => [step.instruction, step.items.map((item) => item.action_id)]), [
    ["先确认是否有相关经历；若有，补充项目、个人职责和结果；若没有，就标记为待确认。", ["action-req-2", "action-req-3"]],
    ["补充使用场景、个人负责部分、规模或结果，帮助判断材料能否支持该要求。", ["action-req-5"]],
  ]);
  assert.equal(groups[0]!.completions.length, 1);
  assert.deepEqual(groupActions([]), []);
});

test("没被行动覆盖的要求单独列出来", () => {
  const actions = [{ action_id: "a", action_type: "collect_personal_evidence", target_requirement_ids: ["req-2"], action: "", completion_evidence: "" }];
  assert.deepEqual(requirementsWithoutAction(["req-2", "req-7", "req-8"], actions), ["req-7", "req-8"]);
  assert.deepEqual(requirementsWithoutAction(["req-2"], actions), []);
});

test("页头只数会参与分析的要求", () => {
  assert.deepEqual(reviewCounts([{ decision: "accepted" }, { decision: "excluded" }, { decision: "accepted" }]), { accepted: 2, excluded: 1 });
  assert.deepEqual(reviewCounts([]), { accepted: 0, excluded: 0 });
});
