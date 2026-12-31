import assert from "node:assert/strict";
import { test } from "node:test";
import { PROFILE_KEY, clearProfileDrafts, deleteProfileDraft, readProfileDrafts, saveProfileDraft } from "./profile-draft.ts";
import { PENDING_ROLE_KEY, ROLES_KEY, clearRoles, deleteRole, readRoles, saveRole, stageRoleForResearch, takeStagedRole } from "./roles.ts";
import type { StorageLike } from "./workspace-store.ts";

const ROLE_A = "11111111-1111-4111-8111-111111111111";
const ROLE_B = "22222222-2222-4222-8222-222222222222";

function memoryStorage(seed: Record<string, string> = {}): StorageLike & { data: Record<string, string> } {
  const data: Record<string, string> = { ...seed };
  return {
    data,
    getItem: (key) => (key in data ? data[key]! : null),
    setItem: (key, value) => { data[key] = value; },
    removeItem: (key) => { delete data[key]; },
  };
}

test("saves and updates local profile facts", () => {
  const storage = memoryStorage();
  saveProfileDraft({ id: ROLE_A, statement: "用 FastAPI 做过两年半后端服务", evidence: "self_reported" }, storage, new Date("2026-01-01T00:00:00Z"));
  saveProfileDraft({ id: ROLE_B, statement: "没有向量数据库调优经验", evidence: "insufficient" }, storage, new Date("2026-01-02T00:00:00Z"));

  const facts = readProfileDrafts(storage);
  assert.deepEqual(facts.map((fact) => fact.id), [ROLE_B, ROLE_A]);
  assert.equal(facts[1]!.evidence, "self_reported");

  saveProfileDraft({ id: ROLE_A, statement: "用 FastAPI 做过三年后端服务", evidence: "self_reported" }, storage, new Date("2026-01-03T00:00:00Z"));
  const updated = readProfileDrafts(storage);
  assert.equal(updated.length, 2);
  assert.equal(updated[0]!.id, ROLE_A);
  assert.match(updated[0]!.statement, /三年/);
});

test("rejects invalid local profile facts", () => {
  const storage = memoryStorage();
  saveProfileDraft({ statement: "   ", evidence: "self_reported" }, storage);
  saveProfileDraft({ statement: "x".repeat(501), evidence: "self_reported" }, storage);
  assert.equal(storage.getItem(PROFILE_KEY), null);
  assert.deepEqual(readProfileDrafts(storage), []);
});

test("deletes and clears local profile facts", () => {
  const storage = memoryStorage();
  saveProfileDraft({ id: ROLE_A, statement: "事实一", evidence: "self_reported" }, storage);
  saveProfileDraft({ id: ROLE_B, statement: "事实二", evidence: "self_reported" }, storage);
  assert.deepEqual(deleteProfileDraft(ROLE_A, storage).map((fact) => fact.id), [ROLE_B]);
  assert.deepEqual(clearProfileDrafts(storage), []);
  assert.deepEqual(readProfileDrafts(storage), []);
});

test("stores role snapshots and sorts newest first", () => {
  const storage = memoryStorage();
  saveRole({ id: ROLE_A, title: "后端工程师", company: "示例公司", text: "负责服务开发", sourceUrl: "https://jobs.example.invalid/role/1" }, storage, new Date("2026-01-01T00:00:00Z"));
  saveRole({ id: ROLE_B, title: "Agent 工程师", text: "负责 Agent 编排" }, storage, new Date("2026-01-02T00:00:00Z"));

  const roles = readRoles(storage);
  assert.deepEqual(roles.map((role) => role.title), ["Agent 工程师", "后端工程师"]);
  assert.equal(roles[0]!.company, null);
  assert.equal(roles[1]!.company, "示例公司");
  assert.equal(roles[1]!.sourceUrl, "https://jobs.example.invalid/role/1");
});

test("rejects empty role snapshots and tolerates corrupt storage", () => {
  const storage = memoryStorage({ [ROLES_KEY]: "[{bad json" });
  assert.deepEqual(readRoles(storage), []);
  saveRole({ title: "", text: "正文" }, storage);
  assert.deepEqual(readRoles(storage), []);
});

test("role source links accept only credential-free HTTP(S) URLs", () => {
  const storage = memoryStorage();
  saveRole({ id: ROLE_A, title: "岗位", text: "要求", sourceUrl: "javascript:alert(1)" }, storage);
  assert.equal(readRoles(storage)[0]!.sourceUrl, null);
  saveRole({ id: ROLE_A, title: "岗位", text: "要求", sourceUrl: "https://user:pass@jobs.example.invalid/1" }, storage);
  assert.equal(readRoles(storage)[0]!.sourceUrl, null);
  saveRole({ id: ROLE_A, title: "岗位", text: "要求", sourceUrl: "https://jobs.example.invalid/1" }, storage);
  assert.equal(readRoles(storage)[0]!.sourceUrl, "https://jobs.example.invalid/1");
});

test("deleting a role keeps the others and clearing empties the list", () => {
  const storage = memoryStorage();
  saveRole({ id: ROLE_A, title: "岗位一", text: "正文一" }, storage);
  saveRole({ id: ROLE_B, title: "岗位二", text: "正文二" }, storage);
  assert.deepEqual(deleteRole(ROLE_A, storage).map((role) => role.id), [ROLE_B]);
  assert.deepEqual(clearRoles(storage), []);
});

test("staged role handoff is single-read and validated", () => {
  const storage = memoryStorage();
  stageRoleForResearch({ id: ROLE_A, title: "后端工程师", company: null, text: "负责服务开发", updatedAt: "2026-01-01T00:00:00Z" }, storage);
  const staged = takeStagedRole(storage);
  assert.equal(staged?.title, "后端工程师");
  assert.equal(storage.getItem(PENDING_ROLE_KEY), null);
  assert.equal(takeStagedRole(storage), null);

  storage.setItem(PENDING_ROLE_KEY, JSON.stringify({ title: "", text: "x", id: ROLE_A }));
  assert.equal(takeStagedRole(storage), null);
});
