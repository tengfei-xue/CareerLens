import assert from "node:assert/strict";
import { test } from "node:test";
import { setupFocusFromContext, setupFocusFromReceipt, setupFocusPending } from "./setup-focus.ts";
import type { PreparationPlanReceipt, RolePreparationContext } from "./roles-api.ts";

const requirement = (line: number, overrides: Partial<RolePreparationContext["comparison"]["requirements"][number]> = {}) => ({
  line,
  text: `要求 ${line}`,
  status: "not_mentioned" as const,
  profile_entries: [],
  ...overrides,
});
const decision = (line: number, status: "has_experience" | "no_experience" | "unsure" | null) => ({
  requirement_line: line, requirement_sha256: "sha-" + line, revision: 1, is_current: true, status, detail: null, origin: "user_self_report" as const,
});
const context = (requirements: ReturnType<typeof requirement>[], decisions: ReturnType<typeof decision>[]): RolePreparationContext => ({
  schema_version: "role-preparation-context-v1",
  role: { id: "role-1" } as RolePreparationContext["role"],
  profile: { revision: 1, content_sha256: "sha" },
  comparison: {
    schema_version: "role-profile-comparison-v1", role_id: "role-1", role_revision: 1, role_sha256: "sha",
    profile_revision: 1, profile_sha256: "sha", requirements,
    summary: { requirement_count: requirements.length, related_background_count: 0, not_mentioned_count: 0 },
    comparison_sha256: "sha", interpretation: "not_mentioned_means_unknown",
  },
  decisions,
});
const receipt = (focus: Array<{ line: number; status: "related_background" | "not_mentioned"; self_report_status?: "has_experience" | "no_experience" | "unsure" }>): PreparationPlanReceipt => ({
  id: "draft-1", created_at: "2026-12-17T00:00:00Z", digest: "digest",
  snapshot: {
    schema_version: "interview-preparation-plan-v2",
    role: { id: "role-1", revision: 1, sha256: "sha", title: "全栈工程师", company: null, description: "" },
    profile: { version_id: "v1", revision: 1, sha256: "sha" },
    preparation_focus: focus.map((item) => ({ ...item, role_requirement: `要求 ${item.line}`, related_background: [] })),
    deliverables: ["gap_report"],
    time_budget_seconds: 600,
    generation: { kind: "deterministic_saved_text_comparison", external_processing: false, interpretation: "not_mentioned_means_unknown" },
  },
});

test("自述按条目编号对应，不按数组位置", () => {
  const items = setupFocusFromContext(context(
    [requirement(1), requirement(2), requirement(3)],
    [decision(3, "has_experience"), decision(1, "no_experience")],
  ));
  assert.deepEqual(items.map((item) => [item.line, item.coverage, item.selfReport]), [
    [1, "missing", "no_experience"],
    [2, "missing", null],
    [3, "covered", "has_experience"],
  ]);
});

test("部分对应与已答复的条目不计入待补充", () => {
  const items = setupFocusFromContext(context([
    requirement(1, { status: "related_background", skill_coverage: [{ name: "React", mentioned: true }, { name: "Python", mentioned: false }] }),
    requirement(2),
    requirement(3, { status: "related_background" }),
    requirement(4),
    requirement(5),
  ], [decision(4, "no_experience"), decision(5, "unsure")]));
  assert.deepEqual(items.map((item) => item.coverage), ["partial", "missing", "covered", "missing", "unsure"]);
  assert.deepEqual(setupFocusPending(items).map((item) => item.line), [1, 2]);
});

test("技能提过但没对上经历时不算有对应", () => {
  const items = setupFocusFromContext(context([requirement(1, { skill_coverage: [{ name: "React", mentioned: true }] })], []));
  assert.equal(items[0].coverage, "missing");
  assert.equal(items[0].mentioned, true);
  assert.deepEqual(setupFocusPending(items).map((item) => item.line), [1]);
});

test("已保存草案与实时上下文对同一条给出相同判定", () => {
  const live = setupFocusFromContext(context([
    requirement(1, { status: "related_background" }),
    requirement(2),
    requirement(3),
  ], [decision(3, "has_experience")]));
  const saved = setupFocusFromReceipt(receipt([
    { line: 1, status: "related_background" },
    { line: 2, status: "not_mentioned" },
    { line: 3, status: "not_mentioned", self_report_status: "has_experience" },
  ]));
  assert.deepEqual(saved.map((item) => [item.line, item.coverage, item.selfReport]), live.map((item) => [item.line, item.coverage, item.selfReport]));
  assert.deepEqual(setupFocusPending(saved).map((item) => item.line), [2]);
});
