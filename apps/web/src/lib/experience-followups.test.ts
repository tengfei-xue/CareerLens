import assert from "node:assert/strict";
import test from "node:test";
import { experienceFollowupsAvailable } from "./experience-followups.ts";
import type { ResearchReport } from "./research-api.ts";

const roleId = "8ed46c30-8fcc-53c0-a19d-56488015cc8c";

function report(overrides: {
  adapter?: string;
  roleId?: string;
  answerStatus?: "has_experience" | "no_experience" | "unsure" | "skipped";
  actions?: string[];
}): ResearchReport {
  const { adapter = "deepseek-strict-preparation-report-v5", roleId: id = roleId,
    answerStatus = "has_experience", actions = ["经历追问：讲讲你做过的项目"] } = overrides;
  return {
    ...(id ? { role_id: id } : {}),
    body_json: {
      schema_version: "research-report-v1",
      adapter,
      goal: "准备",
      claims: [],
      unknowns: [],
      preparation: {
        schema_version: "interview-preparation-report-v1",
        method: "model-requirement-actions-v1",
        draft_id: "feafdbb8-8c8c-4b52-8b1d-4f5a4c1b9a10",
        draft_digest: "0".repeat(64),
        sections: [{
          kind: "gap_report",
          items: [{
            requirement_line: 8,
            requirement: "熟悉分布式系统",
            background_status: "related_background",
            related_background: [],
            ...(answerStatus ? { answer_status: answerStatus } : {}),
            actions,
            citation_ids: [],
            material_status: "keyword_related",
          }],
        }],
        limitations: ["资料有限"],
      },
    },
    citations: [],
  };
}

test("v5 报告中存在已补充经历的追问时可用", () => {
  assert.equal(experienceFollowupsAvailable(report({})), true);
});

test("缺少经历追问动作时不可用", () => {
  assert.equal(experienceFollowupsAvailable(report({ actions: ["补充项目细节"] })), false);
  assert.equal(experienceFollowupsAvailable(report({ answerStatus: "no_experience" })), false);
});

test("非 v5 适配器或缺少岗位绑定时不可用", () => {
  assert.equal(experienceFollowupsAvailable(report({ adapter: "deepseek-strict-preparation-report-v4" })), false);
  assert.equal(experienceFollowupsAvailable(report({ roleId: "" })), false);
});
