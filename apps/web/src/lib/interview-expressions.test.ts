import assert from "node:assert/strict";
import test from "node:test";
import {
  INTERVIEW_EXPRESSION_LIMITS,
  parseInterviewExpressions,
  type InterviewExpressions,
} from "./interview-expressions.ts";

type Json = Record<string, any>;

const allowedRequirements = [
  { line: 1, text: "能够处理任务中断与恢复" },
  { line: 2, text: "能够清晰说明技术取舍" },
] as const;

function fixture(): InterviewExpressions {
  return {
    schema_version: "interview-expression-outlines-v1",
    role_title: "RAG 应用工程师",
    outlines: [
      {
        kind: "self_introduction",
        prompts: ["用一句话说明求职方向", "讲述与岗位最相关的经历"],
        source: {
          origin: "profile",
          label: "职业概况",
          excerpt: "后端开发经验，关注检索与知识库问答。",
        },
      },
      {
        kind: "project_story",
        prompts: ["说明项目背景与目标", "说明个人职责与结果"],
      },
      {
        kind: "behavioral_answer",
        prompts: ["按情境、任务、行动、结果组织回答"],
        source: {
          origin: "answer",
          label: "本次补充",
          excerpt: "我处理过任务中断后的恢复。",
        },
        requirement: {
          line: 1,
          text: "能够处理任务中断与恢复",
        },
      },
    ],
  };
}

function candidate(): Json {
  return structuredClone(fixture()) as Json;
}

test("parses exactly three ordered kinds with kind-specific provenance", () => {
  const parsed = parseInterviewExpressions(fixture(), allowedRequirements);

  assert.deepEqual(parsed.outlines.map((outline) => outline.kind), [
    "self_introduction",
    "project_story",
    "behavioral_answer",
  ]);
  assert.equal(parsed.outlines[0].source?.origin, "profile");
  assert.equal(parsed.outlines[1].source, undefined);
  assert.equal(parsed.outlines[2].source?.origin, "answer");
  assert.deepEqual(parsed.outlines[2].requirement, allowedRequirements[0]);
});

test("accepts omitted sources for actionable empty states", () => {
  const value = candidate();
  delete value.outlines[0].source;
  delete value.outlines[2].source;

  const parsed = parseInterviewExpressions(value, allowedRequirements);

  assert.equal(parsed.outlines[0].source, undefined);
  assert.equal(parsed.outlines[2].source, undefined);
  assert.deepEqual(parsed.outlines[0].prompts, fixture().outlines[0].prompts);
});

test("validates behavioral requirements against an optional allowed list", () => {
  assert.doesNotThrow(() => parseInterviewExpressions(fixture()));
  assert.doesNotThrow(() => parseInterviewExpressions(fixture(), allowedRequirements));
  assert.throws(
    () => parseInterviewExpressions(fixture(), []),
    /Invalid interview expression requirement/,
  );

  const wrongLine = fixture();
  wrongLine.outlines[2].requirement.line = 9;
  assert.throws(
    () => parseInterviewExpressions(wrongLine, allowedRequirements),
    /Invalid interview expression requirement/,
  );

  const wrongText = fixture();
  wrongText.outlines[2].requirement.text = "不同的岗位要求";
  assert.throws(
    () => parseInterviewExpressions(wrongText, allowedRequirements),
    /Invalid interview expression requirement/,
  );
});

test("rejects wrong kind order, missing prompts and non-behavioral requirements", () => {
  const reversed = candidate();
  reversed.outlines.reverse();
  assert.throws(() => parseInterviewExpressions(reversed), /Invalid interview expression outline/);

  const missingOutline = candidate();
  missingOutline.outlines.pop();
  assert.throws(() => parseInterviewExpressions(missingOutline), /Invalid interview expressions/);

  const emptyPrompts = candidate();
  emptyPrompts.outlines[0].prompts = [];
  assert.throws(() => parseInterviewExpressions(emptyPrompts), /Invalid interview expression outline/);

  const blankPrompt = candidate();
  blankPrompt.outlines[1].prompts = [" "];
  assert.throws(() => parseInterviewExpressions(blankPrompt), /Invalid interview expression outline/);

  const sparsePrompt = candidate();
  sparsePrompt.outlines[1].prompts = new Array(1);
  assert.throws(() => parseInterviewExpressions(sparsePrompt), /Invalid interview expression outline/);

  const nonBehavioralRequirement = candidate();
  nonBehavioralRequirement.outlines[0].requirement = { line: 1, text: "Python" };
  assert.throws(() => parseInterviewExpressions(nonBehavioralRequirement), /Invalid interview expression outline/);

  const missingRequirement = candidate();
  delete missingRequirement.outlines[2].requirement;
  assert.throws(() => parseInterviewExpressions(missingRequirement), /Invalid interview expression requirement/);
});

test("rejects provenance that does not match the outline kind", () => {
  const answerForProfile = candidate();
  answerForProfile.outlines[0].source.origin = "answer";
  assert.throws(() => parseInterviewExpressions(answerForProfile), /Invalid profile expression source/);

  const profileForAnswer = candidate();
  profileForAnswer.outlines[2].source.origin = "profile";
  assert.throws(() => parseInterviewExpressions(profileForAnswer), /Invalid behavioral answer source/);
});

test("bounds role titles, prompts, source text and requirement text", () => {
  const roleTitle = candidate();
  roleTitle.role_title = "x".repeat(INTERVIEW_EXPRESSION_LIMITS.roleTitle + 1);
  assert.throws(() => parseInterviewExpressions(roleTitle), /Invalid interview expressions/);

  const prompt = candidate();
  prompt.outlines[0].prompts = ["x".repeat(INTERVIEW_EXPRESSION_LIMITS.prompt + 1)];
  assert.throws(() => parseInterviewExpressions(prompt), /Invalid interview expression outline/);

  const label = candidate();
  label.outlines[0].source.label = "x".repeat(INTERVIEW_EXPRESSION_LIMITS.sourceLabel + 1);
  assert.throws(() => parseInterviewExpressions(label), /Invalid interview expression source/);

  const excerpt = candidate();
  excerpt.outlines[0].source.excerpt = "x".repeat(INTERVIEW_EXPRESSION_LIMITS.sourceExcerpt + 1);
  assert.throws(() => parseInterviewExpressions(excerpt), /Invalid interview expression source/);

  const requirement = candidate();
  requirement.outlines[2].requirement.text =
    "x".repeat(INTERVIEW_EXPRESSION_LIMITS.requirementText + 1);
  assert.throws(() => parseInterviewExpressions(requirement), /Invalid interview expression requirement/);
});

test("rejects unknown fields and non-positive or fractional requirement lines", () => {
  for (const mutate of [
    (value: Json) => { value.extra = true; },
    (value: Json) => { value.outlines[0].extra = true; },
    (value: Json) => { value.outlines[0].source.extra = true; },
    (value: Json) => { value.outlines[2].requirement.extra = true; },
    (value: Json) => { value.outlines[2].requirement.line = 0; },
    (value: Json) => { value.outlines[2].requirement.line = 1.5; },
  ]) {
    const value = candidate();
    mutate(value);
    assert.throws(() => parseInterviewExpressions(value), /Invalid interview expression/);
  }
});
