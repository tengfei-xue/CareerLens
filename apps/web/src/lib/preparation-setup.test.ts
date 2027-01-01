import assert from "node:assert/strict";
import test from "node:test";
import { assertPreparationDraft, clearSetupDraft, confirmationStillUnknown, PREPARATION_SETUP_KEY, matchingFollowups, preparationFields, preparationInput, readSetupDraft, resolvePreparationRequest, submitPreparationDraft, saveSetupDraft, updatePendingSetupDuration, type SetupDraft } from "./preparation-setup.ts";
import { clearLocalData } from "./privacy-storage.ts";
import type { CreatePreparationPlanInput, PreparationPlanReceipt, RolePreparationContext } from "./roles-api.ts";
import type { ProfilePlan } from "./research-api.ts";

const id = (n: number) => `00000000-0000-4000-8000-${String(n).padStart(12, "0")}`;
const digest = "a".repeat(64);
function storage() {
  const values = new Map<string, string>();
  return { getItem: (key: string) => values.get(key) ?? null,
    setItem: (key: string, value: string) => { values.set(key, value); },
    removeItem: (key: string) => { values.delete(key); } };
}
function input(): Omit<CreatePreparationPlanInput, "request_id"> {
  return { role_id: id(1), role_revision: 2, role_sha256: digest, profile_revision: 4, profile_sha256: digest,
    deliverables: ["gap_report", "interview_checklist"], time_budget_seconds: 600 };
}
function choices(): SetupDraft {
  return { roleId: id(1), selected: ["gap_report"], duration: 1200,
    identity: { requestId: id(2), payloadKey: JSON.stringify(input()) }, draftId: id(3) };
}
function receipt(): PreparationPlanReceipt {
  return { id: id(3), digest, created_at: "2026-11-16T00:00:00Z", snapshot: {
    schema_version: "interview-preparation-plan-v1",
    role: { id: id(1), revision: 2, sha256: digest, title: "后端工程师", company: null, description: "Python 开发\n数据库维护" },
    profile: { version_id: id(4), revision: 4, sha256: digest },
    preparation_focus: [{ line: 1, role_requirement: "Python 开发", status: "not_mentioned", related_background: [] }],
    deliverables: ["gap_report", "interview_checklist"], time_budget_seconds: 600,
    generation: { kind: "deterministic_saved_text_comparison", external_processing: false, interpretation: "not_mentioned_means_unknown" },
  } };
}
function plan(): ProfilePlan {
  const budget = { max_rounds: 1, max_results: 3, timeout_seconds: 600 };
  return { task_id: id(5), run_id: id(6), generation: 1, task_status: "waiting_user", digest, snapshot: {
    schema_version: "profile-plan-v1", request: { goal: "面试准备",
      profile: [{ statement: "Python开发", evidence_status: "self_reported", excerpt: "Python开发" }],
      job: { title: "后端工程师", text: "Python 开发\n数据库维护", origin: "user_pasted_text" }, source_urls: ["https://example.test/source"], budget },
    plan: { revision: 1, status: "pending_confirmation", content: { research_questions: ["Python"], gap_questions: [], source_urls: ["https://example.test/source"], budget } },
    preparation: { retrieval_strategy: "published-keyword-v1", draft_id: id(3), draft_digest: digest, role_id: id(1), role_revision: 2,
      profile_version_id: id(4), profile_revision: 4, deliverables: ["gap_report", "interview_checklist"], time_budget_seconds: 600, source_version_ids: [id(7)] },
  } };
}

test("retry reuses request identity only for the same versions and choices", async () => {
  const original = input();
  const first = await resolvePreparationRequest(null, original, () => id(8));
  assert.strictEqual(await resolvePreparationRequest(first, input(), () => { throw new Error("must not generate"); }), first);
  const changes: Array<(value: ReturnType<typeof input>) => void> = [
    (v) => { v.role_id = id(9); }, (v) => { v.role_revision++; }, (v) => { v.role_sha256 = "b".repeat(64); },
    (v) => { v.profile_revision++; }, (v) => { v.profile_sha256 = "b".repeat(64); },
    (v) => { v.deliverables = ["skill_recommendations"]; }, (v) => { v.time_budget_seconds = 1200; },
  ];
  for (const change of changes) { const value = input(); change(value);
    assert.equal((await resolvePreparationRequest(first, value, () => id(10))).requestId, id(10)); }
});

test("session recovery retains choices, empty selection and saved draft without crossing roles", () => {
  const store = storage(); const value = choices();
  saveSetupDraft(value, store);
  assert.deepEqual(readSetupDraft(id(1), store), value);
  assert.equal(readSetupDraft(id(9), store), null);
  value.selected = []; value.identity = null; value.draftId = null;
  saveSetupDraft(value, store);
  assert.deepEqual(readSetupDraft(id(1), store), value);
  clearSetupDraft(store); assert.equal(readSetupDraft(id(1), store), null);
});

test("malformed or blocked session storage never prevents preparation", () => {
  const store = storage();
  for (const raw of ["{", "null", "[]", JSON.stringify({ ...choices(), selected: ["gap_report", "gap_report"] }),
    JSON.stringify({ ...choices(), selected: ["unknown"] }), JSON.stringify({ ...choices(), duration: 900 }),
    JSON.stringify({ ...choices(), draftId: "bad" }), JSON.stringify({ ...choices(), identity: { requestId: "bad", payloadKey: "x" } })]) {
    store.setItem(PREPARATION_SETUP_KEY, raw); assert.equal(readSetupDraft(id(1), store), null);
  }
  const blocked = { getItem: () => { throw new Error("blocked"); },
    setItem: () => { throw new Error("blocked"); }, removeItem: () => { throw new Error("blocked"); } };
  assert.equal(readSetupDraft(id(1), blocked), null);
  assert.doesNotThrow(() => saveSetupDraft(choices(), blocked));
  assert.doesNotThrow(() => clearSetupDraft(blocked));
});

test("late preference defaults update an unsent draft without replacing submitted drafts", () => {
  const store = storage();
  const draft = { ...choices(), selected: ["skill_recommendations" as const], identity: null, draftId: null };
  saveSetupDraft(draft, store);

  updatePendingSetupDuration(draft.roleId, 600, store);
  assert.deepEqual(readSetupDraft(draft.roleId, store), { ...draft, duration: 600 });

  const submitted = { ...draft, identity: { requestId: id(4), payloadKey: "payload" } };
  saveSetupDraft(submitted, store);
  updatePendingSetupDuration(draft.roleId, 600, store);
  assert.deepEqual(readSetupDraft(draft.roleId, store), submitted);

  const saved = { ...draft, draftId: id(5) };
  saveSetupDraft(saved, store);
  updatePendingSetupDuration(draft.roleId, 600, store);
  assert.deepEqual(readSetupDraft(draft.roleId, store), saved);
});

test("task privacy cleanup removes preparation recovery but preserves unrelated session data", () => {
  const store = storage(); saveSetupDraft(choices(), store); store.setItem("unrelated", "keep");
  assert.equal(clearLocalData("tasks", { local: storage(), session: store }), true);
  assert.equal(store.getItem(PREPARATION_SETUP_KEY), null); assert.equal(store.getItem("unrelated"), "keep");
});

test("review accepts server-normalized role text and rejects mismatched frozen versions", () => {
  assert.doesNotThrow(() => assertPreparationDraft(plan(), receipt()));
  const multiline = receipt(); multiline.snapshot.role.description = " Python 开发\r\n数据库维护 \r\n";
  assert.doesNotThrow(() => assertPreparationDraft(plan(), multiline));
  const changes: Array<(value: PreparationPlanReceipt) => void> = [
    (v) => { v.id = id(9); }, (v) => { v.digest = "b".repeat(64); },
    (v) => { v.snapshot.role.id = id(9); }, (v) => { v.snapshot.role.revision++; },
    (v) => { v.snapshot.role.title = "前端工程师"; }, (v) => { v.snapshot.role.description += " extra"; },
    (v) => { v.snapshot.profile.version_id = id(9); }, (v) => { v.snapshot.profile.revision++; },
    (v) => { v.snapshot.deliverables = ["skill_recommendations"]; }, (v) => { v.snapshot.time_budget_seconds = 1200; },
  ];
  for (const change of changes) { const value = receipt(); change(value);
    assert.throws(() => assertPreparationDraft(plan(), value), /版本不一致/); }
  const unbound = plan(); delete unbound.snapshot.preparation;
  assert.throws(() => assertPreparationDraft(unbound, receipt()), /版本不一致/);
});

test("review requires every frozen memory copy in the request that will be processed", () => {
  const selection = { id: id(12), revision: 2, statement: "写过恢复脚本", excerpt: "写过恢复脚本并演练", evidence_status: "self_reported" as const };
  const saved = receipt();
  saved.snapshot.memory_selection = [selection];
  const current = plan();
  assert.throws(() => assertPreparationDraft(current, saved), /版本不一致/);
  const { statement, excerpt, evidence_status } = selection;
  current.snapshot.request.profile.push({ statement, excerpt, evidence_status });
  assert.doesNotThrow(() => assertPreparationDraft(current, saved));
  current.snapshot.request.profile[1].excerpt = null;
  assert.throws(() => assertPreparationDraft(current, saved), /版本不一致/);
});

test("a pending read cannot resolve a timed-out confirmation of the same version", () => {
  const current = plan();
  const attempt = { revision: 1, digest };
  assert.equal(confirmationStillUnknown(attempt, current), true);
  assert.equal(confirmationStillUnknown(null, current), false);
  current.snapshot.plan.status = "confirmed";
  assert.equal(confirmationStillUnknown(attempt, current), false);
  current.snapshot.plan.status = "rejected";
  assert.equal(confirmationStillUnknown(attempt, current), false);
  current.snapshot.plan.status = "pending_confirmation"; current.snapshot.plan.revision = 2;
  assert.equal(confirmationStillUnknown(attempt, current), false);
  current.snapshot.plan.revision = 1; current.digest = "b".repeat(64);
  assert.equal(confirmationStillUnknown(attempt, current), false);
});

test("editing a historical draft keeps its answers and settings on exactly the original role version", () => {
  const saved = receipt();
  const answer = { line: 1, answer: "维护过线上服务" };
  saved.snapshot.followup_task_id = id(7);
  saved.snapshot.followup_answers = [answer];
  saved.snapshot.focus = "旧重点";
  saved.snapshot.interview_date = "2027-02-15";
  saved.snapshot.memory_selection = [{ id: id(9), revision: 3, statement: "经历", excerpt: null, evidence_status: "self_reported" }];
  const context = { role: { id: id(1), revision: 2, content_sha256: digest },
    profile: { revision: 4, content_sha256: digest } } as RolePreparationContext;
  const fields = { ...preparationFields(saved), notes: " 新重点 " };
  assert.deepEqual(preparationInput(context, fields, matchingFollowups(saved, context.role)), {
    ...input(), memory_references: [{ id: id(9), revision: 3 }],
    followup_task_id: id(7), followup_answers: [answer], focus: "新重点", interview_date: "2027-02-15",
  });
  for (const change of [{ id: id(2) }, { revision: 3 }, { content_sha256: "b".repeat(64) }]) {
    assert.deepEqual(matchingFollowups(saved, { ...context.role, ...change }), {});
  }
});

test("session identity reuses legacy keys without persisting answers or focus text", async () => {
  const payload = { ...input(), focus: "准备重点", followup_task_id: id(4), followup_answers: [{ line: 1, answer: "个人回答" }] };
  const legacy = { requestId: id(2), payloadKey: JSON.stringify(payload) };
  const identity = await resolvePreparationRequest(legacy, payload);
  assert.equal(identity.requestId, legacy.requestId);
  assert.match(identity.payloadKey, /^[0-9a-f]{64}$/);
  const store = storage();
  saveSetupDraft({ ...choices(), identity }, store);
  assert.doesNotMatch(store.getItem(PREPARATION_SETUP_KEY)!, /准备重点|个人回答/);
  const changed = await resolvePreparationRequest(identity, { ...payload, followup_answers: [{ line: 1, answer: "修订" }] });
  assert.notEqual(changed.requestId, identity.requestId);
});

test("only an explicit request collision gets one new identity when saving a draft", async () => {
  const originalFetch = globalThis.fetch;
  const requests: string[] = [];
  const tracked: string[] = [];
  try {
    globalThis.fetch = async (_, init) => {
      requests.push(JSON.parse(String(init?.body)).request_id);
      if (requests.length === 1) return Response.json({ error: { code: "PREPARATION_REQUEST_ID_CONFLICT" } }, { status: 409 });
      if (requests.length === 2) return Response.json(receipt(), { status: 201 });
      return Response.json({ error: { code: "PREPARATION_CONTEXT_STALE" } }, { status: 409 });
    };
    const remember = (v: NonNullable<SetupDraft["identity"]>) => { tracked.push(v.requestId); };
    const saved = await submitPreparationDraft(input(), null, remember);
    assert.equal(saved.id, id(3));
    assert.equal(requests.length, 2);
    assert.notEqual(requests[0], requests[1]);
    await assert.rejects(submitPreparationDraft(input(), null, remember));
    assert.equal(requests.length, 3);
    assert.deepEqual(requests, tracked);
  } finally { globalThis.fetch = originalFetch; }
});
