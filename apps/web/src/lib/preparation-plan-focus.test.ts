import assert from "node:assert/strict";
import { test } from "node:test";
import { answeredLines, backgroundNote, focusCovered, supplementedLines } from "./preparation-plan-focus.ts";
import type { TaskAnswer, TaskQuestion } from "./task-interaction.ts";

type Item = Parameters<typeof backgroundNote>[0];

function item(overrides: Partial<Item> = {}): Item {
  return {
    line: 6,
    role_requirement: "有高并发交易系统经验者优先。",
    status: "not_mentioned",
    related_background: [],
    ...overrides,
  } as Item;
}

const question = (line: number, id = `q${line}`): TaskQuestion => ({
  id, requirement_line: line, requirement: `要求 ${line}`, prompt: "请补充。", reason: "background_not_mentioned", can_skip: true,
});
const answer = (id: string, status: TaskAnswer["status"], detail = ""): TaskAnswer => ({ question_id: id, status, detail });

test("reports background titles when the profile already mentions the requirement", () => {
  const supplemented = supplementedLines([]);
  const covered = item({
    status: "related_background",
    related_background: [
      { id: "a", title: "Java 后端工程师" },
      { id: "b", title: "订单履约平台" },
      { id: "c", title: "职业概况" },
    ],
  });
  assert.equal(backgroundNote(covered, supplemented), "已有经历：Java 后端工程师、订单履约平台");
});

test("drops the field label when only the section title remains", () => {
  const covered = item({
    status: "related_background",
    related_background: [{ id: "a", title: "职业概况" }],
  });
  assert.equal(backgroundNote(covered, supplementedLines([])), "已有相关经历");
});

test("says the background lacks the requirement without a supplement", () => {
  assert.equal(backgroundNote(item(), supplementedLines([])), "个人背景暂未提及");
});

test("does not claim there is no record when this plan carries a supplement", () => {
  const answers = [{ line: 6, answer: "负责下单接口拆分。" }];
  assert.equal(backgroundNote(item(), supplementedLines(answers)), "个人背景暂未提及，本次已补充");
});

test("keeps the unsupplemented wording on other lines of the same plan", () => {
  const answers = [{ line: 6, answer: "负责下单接口拆分。" }];
  const supplemented = supplementedLines(answers);
  assert.equal(backgroundNote(item({ line: 3 }), supplemented), "个人背景暂未提及");
});

test("treats a missing supplement list as no supplement", () => {
  assert.equal(backgroundNote(item(), supplementedLines(undefined)), "个人背景暂未提及");
});

test("answers are matched to a requirement by its line, not by array position", () => {
  const answered = answeredLines([{ questions: [question(2, "a"), question(4, "b")], answers: [answer("b", "no_experience"), answer("a", "has_experience", "做过")] }]);
  assert.deepEqual([...answered], [[2, "has_experience"], [4, "no_experience"]]);
});

test("a later round re-asking the same line replaces the earlier answer", () => {
  const answered = answeredLines([
    { questions: [question(6)], answers: [answer("q6", "has_experience", "做过一点")] },
    { questions: [question(6)], answers: [answer("q6", "unsure")] },
  ]);
  assert.equal(answered.get(6), "unsure");
});

test("a question without an answer is not treated as answered", () => {
  const answered = answeredLines([{ questions: [question(3)], answers: [] }]);
  assert.equal(answered.has(3), false);
  assert.equal(backgroundNote(item({ line: 3 }), supplementedLines([]), answered), "个人背景暂未提及");
});

test("an answered line reports the answer instead of the missing background", () => {
  const supplemented = supplementedLines([]);
  const answered = answeredLines([{ questions: [question(2), question(4), question(6)], answers: [
    answer("q2", "has_experience", "做过"), answer("q4", "no_experience"), answer("q6", "unsure"),
  ] }]);
  assert.equal(backgroundNote(item({ line: 2 }), supplemented, answered), "你确认有相关经历");
  assert.equal(backgroundNote(item({ line: 4 }), supplemented, answered), "你标记为暂未做过");
  assert.equal(backgroundNote(item({ line: 6 }), supplemented, answered), "你标记为暂不确定");
  assert.equal(backgroundNote(item({ line: 7 }), supplemented, answered), "个人背景暂未提及");
});

test("skipping is not an answer about the requirement", () => {
  const answered = answeredLines([{ questions: [question(6)], answers: [answer("q6", "skipped")] }]);
  assert.equal(backgroundNote(item(), supplementedLines([]), answered), "个人背景暂未提及，你暂时跳过了这一条");
  assert.equal(backgroundNote(item({ status: "related_background", related_background: [{ id: "a", title: "订单履约平台" }] }), supplementedLines([]), answered), "已有经历：订单履约平台");
  assert.equal(focusCovered(item(), supplementedLines([]), answered), false);
});

test("an answer about a requirement overrides what the saved background shows", () => {
  const covered = item({ status: "related_background", related_background: [{ id: "a", title: "订单履约平台" }] });
  const answered = answeredLines([{ questions: [question(6)], answers: [answer("q6", "no_experience")] }]);
  assert.equal(backgroundNote(covered, supplementedLines([]), answered), "你标记为暂未做过");
  assert.equal(focusCovered(covered, supplementedLines([]), answered), false);
});

test("the self-report saved with the draft is used when this plan has no answer", () => {
  const reported = item({ self_report_status: "has_experience" });
  assert.equal(backgroundNote(reported, supplementedLines([])), "你确认有相关经历");
  assert.equal(focusCovered(reported, supplementedLines([])), true);
  const answered = answeredLines([{ questions: [question(6)], answers: [answer("q6", "no_experience")] }]);
  assert.equal(backgroundNote(reported, supplementedLines([]), answered), "你标记为暂未做过");
});

test("coverage matches the wording beside it", () => {
  const none = supplementedLines([]);
  assert.equal(focusCovered(item({ status: "related_background", related_background: [{ id: "a", title: "订单履约平台" }] }), none), true);
  assert.equal(focusCovered(item(), none), false);
  assert.equal(focusCovered(item(), supplementedLines([{ line: 6, answer: "负责下单接口拆分。" }])), true);
  for (const [status, covered] of [["has_experience", true], ["no_experience", false], ["unsure", false], ["skipped", false]] as const) {
    const answered = answeredLines([{ questions: [question(6)], answers: [answer("q6", status, status === "has_experience" ? "做过" : "")] }]);
    assert.equal(focusCovered(item(), none, answered), covered, status);
  }
});
