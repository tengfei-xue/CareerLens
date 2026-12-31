import assert from "node:assert/strict";
import test from "node:test";
import { diagnosticDraftFromRole, diagnosticFacts, diagnosticFactsFromMemory, diagnosticFactsFromProfile, usableMemoryFacts } from "./diagnostic-prefill.ts";
import type { MemoryFact, MemorySuggestion } from "./memory-api.ts";
import type { RoleRecord } from "./roles-api.ts";

function fact(overrides: Partial<MemoryFact> = {}): MemoryFact {
  return { id: "00000000-0000-4000-8000-000000000001", revision: 1, statement: "用 FastAPI 做过两年后端服务",
    evidence_status: "self_reported", excerpt: null, status: "active", provenance_kind: "profile_work",
    confirmed_at: "2026-01-01T00:00:00Z", created_at: "2026-01-01T00:00:00Z", updated_at: "2026-01-01T00:00:00Z",
    expires_at: null, last_used_at: null, last_used_task_id: null, ...overrides };
}
function role(overrides: Partial<RoleRecord> = {}): RoleRecord {
  return { id: "00000000-0000-4000-8000-000000000002", revision: 1, title: "全栈工程师", company: "星海数据",
    location: "杭州", source_kind: "manual", source_url: null, description: "负责数据平台前后端功能开发。",
    content_sha256: "a".repeat(64), created_at: "2026-01-01T00:00:00Z", archived: false, ...overrides };
}

test("a saved role fills the job fields so the user does not retype them", () => {
  const draft = diagnosticDraftFromRole(role());
  assert.equal(draft.title, "全栈工程师");
  assert.equal(draft.description, "负责数据平台前后端功能开发。");
  assert.equal(draft.roleId, "00000000-0000-4000-8000-000000000002");
  assert.deepEqual(draft.facts, []);
});

test("an over-long role description is trimmed to the size the analysis accepts", () => {
  const draft = diagnosticDraftFromRole(role({ description: "岗".repeat(12050) }));
  assert.equal(draft.description.length, 12000);
});

test("saved and still valid experiences are reused as analysis facts", () => {
  const facts = [
    fact(),
    fact({ id: "00000000-0000-4000-8000-000000000003", statement: "主导过组件库建设" }),
  ];
  assert.deepEqual(diagnosticFactsFromMemory(facts), ["用 FastAPI 做过两年后端服务", "主导过组件库建设"]);
});

test("invalidated, expired and job-direction entries are never sent as personal evidence", () => {
  const now = Date.parse("2026-06-01T00:00:00Z");
  const facts = [
    fact({ id: "00000000-0000-4000-8000-000000000004", status: "invalidated" }),
    fact({ id: "00000000-0000-4000-8000-000000000005", expires_at: "2026-05-01T00:00:00Z" }),
    fact({ id: "00000000-0000-4000-8000-000000000006", provenance_kind: "profile_target" }),
    fact({ id: "00000000-0000-4000-8000-000000000007", statement: "仍然有效" }),
  ];
  assert.deepEqual(usableMemoryFacts(facts, now).map((item) => item.statement), ["仍然有效"]);
  assert.deepEqual(diagnosticFactsFromMemory(facts), ["仍然有效"]);
});

test("at most twelve experiences are reused and over-long statements are dropped", () => {
  const facts = Array.from({ length: 15 }, (_, index) =>
    fact({ id: `00000000-0000-4000-8000-${String(index).padStart(12, "0")}`, statement: `经历 ${index}` }));
  facts.push(fact({ id: "00000000-0000-4000-8000-000000000099", statement: "长".repeat(501) }));
  const statements = diagnosticFactsFromMemory(facts);
  assert.equal(statements.length, 12);
  assert.equal(statements[0], "经历 0");
});

test("profile work, project and education entries are reusable as facts, job direction is not", () => {
  const suggestions: MemorySuggestion[] = [
    { id: "00000000-0000-4000-8000-000000000010", statement: "求职方向：前端工程师", source: "profile_target" },
    { id: "00000000-0000-4000-8000-000000000011", statement: "工作经历：前端开发工程师。", source: "profile_work" },
    { id: "00000000-0000-4000-8000-000000000012", statement: "项目经历：企业级组件库。", source: "profile_project" },
    { id: "00000000-0000-4000-8000-000000000013", statement: "学习经历：计算机科学与技术 · 本科。", source: "profile_learning" },
    { id: "00000000-0000-4000-8000-000000000014", statement: "任务回答：我做过…", source: "task_answer", task_id: "00000000-0000-4000-8000-000000000015" },
  ];
  assert.deepEqual(diagnosticFactsFromProfile(suggestions), [
    "工作经历：前端开发工程师。", "项目经历：企业级组件库。", "学习经历：计算机科学与技术 · 本科。",
  ]);
});

test("saved experiences win over profile entries and duplicates are not sent twice", () => {
  const suggestions: MemorySuggestion[] = [
    { id: "00000000-0000-4000-8000-000000000020", statement: "用 FastAPI 做过两年后端服务", source: "profile_work" },
    { id: "00000000-0000-4000-8000-000000000021", statement: "项目经历：企业级组件库。", source: "profile_project" },
  ];
  assert.deepEqual(diagnosticFacts({ saved: [fact()], profile: suggestions }), [
    "用 FastAPI 做过两年后端服务", "项目经历：企业级组件库。",
  ]);
});
