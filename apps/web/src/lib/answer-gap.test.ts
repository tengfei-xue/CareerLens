import assert from "node:assert/strict";
import test from "node:test";
import { answerGap, answerGapMessage } from "./answer-gap.ts";
import type { TaskAnswer, TaskQuestion } from "./task-interaction.ts";

const question = (id: string, line: number): TaskQuestion => ({
  id, requirement_line: line, requirement: `要求 ${line}`, prompt: "你做过什么？",
  reason: "background_not_mentioned", can_skip: true,
});
const first = question("a".repeat(24), 11);
const second = question("b".repeat(24), 27);
const answer = (id: string, status: TaskAnswer["status"], detail = ""): TaskAnswer =>
  ({ question_id: id, status, detail });

test("a fully answered batch has no gap", () => {
  assert.deepEqual(answerGap([first, second], [
    answer(first.id, "no_experience"),
    answer(second.id, "has_experience", "做过支付网关"),
  ]), { kind: "none" });
  assert.equal(answerGapMessage({ kind: "none" }), "");
});

test("an untouched batch reports the unanswered question, not a missing description", () => {
  const gap = answerGap([first, second], []);
  assert.deepEqual(gap, { kind: "unanswered", question: first, position: 1, remaining: 2 });
  const message = answerGapMessage(gap);
  assert.match(message, /没有选择，共 2 题/);
  assert.match(message, /第 1 题/);
  assert.equal(message.includes("缺少经历描述"), false);
});

test("the message counts by position on the page, never by the requirement line", () => {
  const message = answerGapMessage(answerGap([first, second], []));
  assert.equal(message.includes("第 11 题"), false);
  assert.equal(message.includes("11"), false);
});

test("a partly answered batch points at the first unanswered question", () => {
  const gap = answerGap([first, second], [answer(first.id, "skipped")]);
  assert.deepEqual(gap, { kind: "unanswered", question: second, position: 2, remaining: 1 });
  assert.match(answerGapMessage(gap), /第 2 题/);
  assert.equal(answerGapMessage(gap).includes("共"), false);
});

test("an unanswered question outranks a missing description so the first gap is the first block", () => {
  const gap = answerGap([first, second], [answer(second.id, "has_experience", "  ")]);
  assert.deepEqual(gap, { kind: "unanswered", question: first, position: 1, remaining: 1 });
});

test("a chosen experience without a description keeps its own guidance", () => {
  const gap = answerGap([first], [answer(first.id, "has_experience", "   ")]);
  assert.deepEqual(gap, { kind: "missing_detail", question: first, position: 1 });
  assert.match(answerGapMessage(gap), /第 1 题选了「有相关经历」，还没有写经历描述/);
});

test("skipped answers never require a description", () => {
  for (const status of ["no_experience", "unsure", "skipped"] as const) {
    assert.deepEqual(answerGap([first], [answer(first.id, status)]), { kind: "none" });
  }
});