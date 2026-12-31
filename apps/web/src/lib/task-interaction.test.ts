import assert from "node:assert/strict";
import test from "node:test";
import { answerCommand, parseTaskInteraction, validateAnswerReceipt } from "./task-interaction.ts";
import { fetchTaskInteraction, saveTaskAnswerDraft, submitTaskAnswers } from "./research-api.ts";
const task = "00000000-0000-4000-8000-000000000001";
const run = "00000000-0000-4000-8000-000000000002";
const question = { id: "a".repeat(24), requirement_line: 1, requirement: "checkpoint recovery", prompt: "你做过什么？", reason: "background_not_mentioned", can_skip: true };
const answer = { question_id: question.id, status: "has_experience" as const, detail: "合成经历" };
const view = () => ({ task_id: task, run_id: run, task_version: 4, available: true, interaction: {
  revision: 1, questions_digest: "b".repeat(64), questions: [{ ...question }], answers: [answer], submitted_at: null,
} });
const batchQuestion = (batchNo: number) => ({ ...question,
  id: batchNo === 1 ? "a".repeat(24) : "d".repeat(24),
  prompt: batchNo === 1 ? "你做过什么？" : "你承担了哪些职责？",
  reason: batchNo === 1 ? "background_not_mentioned" : "background_follow_up" });
const batchView = (batchNo: number) => {
  const current = batchQuestion(batchNo);
  return { task_id: task, run_id: run, task_version: 3 + batchNo, continuation: "review_plan" as const, available: true,
    interaction: { revision: 1, questions_digest: "b".repeat(64), questions: [current],
      answers: [{ ...answer, question_id: current.id }], submitted_at: null,
      batch_no: batchNo, completed_batches: batchNo - 1, max_batches: 3 as const } };
};
test("questions and answers bind to the current task with explicit self report", () => {
  assert.deepEqual(parseTaskInteraction(view(), task), view());
  for (const data of [
    { ...view(), task_id: run }, { ...view(), run_id: "wrong" }, { ...view(), available: false },
    { ...view(), task_version: true },
    { ...view(), interaction: { ...view().interaction, questions: [question, question] } },
    { ...view(), interaction: { ...view().interaction, answers: [{ ...answer, detail: " " }] } },
    { ...view(), interaction: { ...view().interaction, answers: [{ ...answer, question_id: "c".repeat(24) }] } },
    { ...view(), interaction: { ...view().interaction, answers: [{ ...answer, status: "__proto__" }] } },
    { ...view(), interaction: { ...view().interaction, answers: [{ ...answer, status: "skipped" }] } },
  ]) assert.throws(() => parseTaskInteraction(data, task));
  const parsed = parseTaskInteraction(view(), task);
  assert.equal(answerCommand(parsed, [{ ...answer, detail: " 合成经历 " }]).answers[0].detail, "合成经历");
});
test("draft and submit call different endpoints and verify continuation receipt", async () => {
  const original = globalThis.fetch;
  const commands: Array<{ url: string; method: string }> = [];
  const parsed = parseTaskInteraction(view(), task);
  const command = { ...answerCommand(parsed, [answer]), request_id: run };
  const receipt = { task_id: task, run_id: run, request_id: run, expected_version: 4, task_version: 5, revision: 2, event_id: task, delivery_no: 1 };
  globalThis.fetch = async (url, init) => {
    commands.push({ url: String(url), method: init?.method ?? "GET" });
    assert.equal(init?.cache, "no-store");
    return new Response(JSON.stringify(String(url).endsWith("/submit") ? receipt : view()));
  };
  try {
    await fetchTaskInteraction(task);
    await saveTaskAnswerDraft(task, answerCommand(parsed, [answer]));
    assert.deepEqual(await submitTaskAnswers(task, command), receipt);
    assert.deepEqual(commands.map(c => c.method), ["GET", "PUT", "POST"]);
    assert.ok(commands[1].url.endsWith("/interaction/draft"));
    assert.ok(commands[2].url.endsWith("/interaction/submit"));
    for (const changes of [{ task_id: run }, { run_id: task }, { revision: 3 }, { task_version: 4 }, { delivery_no: 0 }, { request_id: task }]) {
      assert.throws(() => validateAnswerReceipt({ ...receipt, ...changes }, task, command));
    }
  } finally { globalThis.fetch = original; }
});

test("model answers return a pending plan binding instead of a queue delivery", () => {
  const projected = { ...view(), continuation: "review_plan" };
  const parsed = parseTaskInteraction(projected, task);
  assert.deepEqual(parsed, projected);
  const command = { ...answerCommand(parsed, [answer]), request_id: run };
  const receipt = { task_id: task, run_id: run, request_id: run, expected_version: 4, task_version: 5,
    revision: 2, continuation: "review_plan", plan_revision: 2, plan_digest: "d".repeat(64) };
  assert.deepEqual(validateAnswerReceipt(receipt, task, command), receipt);
  for (const changed of [{ plan_digest: "invalid" }, { plan_revision: 0 }, { event_id: task, delivery_no: 1 }, { continuation: undefined }]) {
    assert.throws(() => validateAnswerReceipt({ ...receipt, ...changed }, task, command));
  }
});

test("v5 batches preserve progress and send the current batch number", () => {
  const first = parseTaskInteraction(batchView(1), task);
  assert.equal(first.continuation, "review_plan");
  assert.deepEqual(answerCommand(first, [{ ...answer, detail: " 合成经历 " }]), {
    run_id: run, expected_version: 4, expected_revision: 1, batch_no: 1,
    questions_digest: "b".repeat(64),
    answers: [{ ...answer, detail: "合成经历" }],
  });
  const second = parseTaskInteraction(batchView(2), task);
  assert.equal(second.interaction?.questions[0].reason, "background_follow_up");
  assert.equal(answerCommand(second, [{ ...answer, question_id: batchQuestion(2).id }]).batch_no, 2);
});

test("v5 batch bindings require one complete ordered progress group", () => {
  const valid = batchView(2);
  for (const data of [
    { ...valid, interaction: { ...valid.interaction, completed_batches: undefined } },
    { ...valid, interaction: { ...valid.interaction, batch_no: undefined } },
    { ...valid, interaction: { ...valid.interaction, max_batches: 2 } },
    { ...valid, interaction: { ...valid.interaction, batch_no: 4 } },
    { ...valid, interaction: { ...valid.interaction, completed_batches: 0 } },
    { ...valid, interaction: { ...valid.interaction, questions: [{ ...batchQuestion(2), reason: "background_not_mentioned" }] } },
    { ...valid, interaction: { ...valid.interaction, submitted_at: "2026-11-23T00:00:00Z" } },
  ]) assert.throws(() => parseTaskInteraction(data, task));
});

test("v5 intermediate receipt advances exactly one batch", () => {
  const parsed = parseTaskInteraction(batchView(1), task);
  const command = { ...answerCommand(parsed, [{ ...answer, detail: "合成经历" }]), request_id: run };
  const receipt = { task_id: task, run_id: run, request_id: run, expected_version: 4, task_version: 5,
    revision: 2, continuation: "answer_questions", next_batch_no: 2 };
  assert.deepEqual(validateAnswerReceipt(receipt, task, command), receipt);
  for (const changed of [
    { next_batch_no: 1 }, { next_batch_no: 3 }, { continuation: undefined },
    { plan_revision: 2, plan_digest: "d".repeat(64) }, { event_id: task, delivery_no: 1 },
  ]) assert.throws(() => validateAnswerReceipt({ ...receipt, ...changed }, task, command));
  assert.throws(() => validateAnswerReceipt(receipt, task, { ...command, batch_no: 3 }));
});

test("the last local answer batch accepts only a valid run delivery receipt", () => {
  const raw = batchView(2);
  const parsed = parseTaskInteraction({ ...raw, continuation: undefined }, task);
  const command = { ...answerCommand(parsed, [{ ...answer, question_id: raw.interaction.questions[0].id,
    status: "unsure", detail: "" }]), request_id: run };
  const receipt = { task_id: task, run_id: run, request_id: run, expected_version: 5,
    task_version: 6, revision: 2, event_id: task, delivery_no: 1 };
  assert.deepEqual(validateAnswerReceipt(receipt, task, command), receipt);
  assert.throws(() => validateAnswerReceipt({ ...receipt, next_batch_no: 3 }, task, command));
});
