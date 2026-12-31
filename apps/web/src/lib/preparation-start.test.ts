import assert from "node:assert/strict";
import test from "node:test";
import { draftDateLabel, filterPreparationRoles, presetSettings } from "./preparation-start.ts";

test("preparation presets only select capabilities exposed by the existing API", () => {
  assert.deepEqual(presetSettings("all"), {
    deliverables: ["gap_report", "skill_recommendations", "interview_checklist"], timeBudgetSeconds: 1200,
  });
  assert.deepEqual(presetSettings("deep"), { deliverables: ["interview_checklist"], timeBudgetSeconds: 1200 });
  assert.deepEqual(presetSettings("sprint"), { deliverables: ["gap_report", "interview_checklist"], timeBudgetSeconds: 600 });
});

test("role filtering searches company and title without changing the source list", () => {
  const roles = [{ title: "Java 后端", company: "小米" }, { title: "前端工程师", company: null }];
  assert.deepEqual(filterPreparationRoles(roles, " java "), [roles[0]]);
  assert.deepEqual(filterPreparationRoles(roles, "前端"), [roles[1]]);
  assert.deepEqual(filterPreparationRoles(roles, ""), roles);
  assert.notEqual(filterPreparationRoles(roles, ""), roles);
});

test("draft time uses one deterministic format", () => {
  assert.match(draftDateLabel("2026-12-19T10:10:00Z"), /^2026-12-19 18:10$/);
});
