import assert from "node:assert/strict";
import test from "node:test";
import { createPreparationPlan, fetchPreparationPlan } from "./roles-api.ts";
import { ApiError, convertPreparationPlan, fetchProfilePlan, type ProfilePlan } from "./research-api.ts";

const id = (n: number) => `00000000-0000-4000-8000-${String(n).padStart(12, "0")}`;
const source = "https://raw.githubusercontent.com/langchain-ai/langgraph/" + "a".repeat(40) + "/README.md";
const digest = "a".repeat(64);
const originalFetch = globalThis.fetch;
function draft() {
  return { id: id(1), created_at: "2026-11-16T00:00:00Z", digest, snapshot: {
    schema_version: "interview-preparation-plan-v1",
    role: { id: id(2), revision: 2, sha256: digest, title: "后端工程师", company: null, description: "Python 服务开发" },
    profile: { version_id: id(3), revision: 4, sha256: digest },
    preparation_focus: [{ line: 1, role_requirement: "Python 服务开发", status: "related_background",
      related_background: [{ id: "work-1", title: "平台开发" }] }],
    deliverables: ["gap_report", "interview_checklist"] as const, time_budget_seconds: 600,
    generation: { kind: "deterministic_saved_text_comparison", external_processing: false, interpretation: "not_mentioned_means_unknown" },
  } };
}
function boundPlan(): ProfilePlan {
  const budget = { max_rounds: 1, max_results: 3, timeout_seconds: 600 };
  return { task_id: id(4), run_id: id(5), generation: 1, task_status: "waiting_user", digest, snapshot: {
    schema_version: "profile-plan-v1",
    request: { goal: "整理本次面试准备", profile: [{ statement: "Python开发", evidence_status: "self_reported", excerpt: "Python开发" }],
      job: { title: "后端工程师", text: "Python 服务开发", origin: "user_pasted_text" }, source_urls: [source], budget },
    plan: { revision: 1, status: "pending_confirmation", content: {
      research_questions: ["Python服务开发"], gap_questions: ["补充相关经历"], source_urls: [source], budget } },
    preparation: { retrieval_strategy: "published-keyword-v1", draft_id: id(1), draft_digest: digest, role_id: id(2),
      role_revision: 2, profile_version_id: id(3), profile_revision: 4,
      deliverables: ["gap_report", "interview_checklist"], time_budget_seconds: 600, source_version_ids: [id(6)] },
  } };
}

test("background selection metadata retains exact counts and rejects inconsistent values", async () => {
  const plan = boundPlan();
  plan.snapshot.preparation!.background_fragments_total = 21;
  globalThis.fetch = async () => Response.json(plan);
  try {
    assert.equal((await fetchProfilePlan(id(4))).snapshot.preparation!.background_fragments_total, 21);
    plan.snapshot.preparation!.background_fragments_total = 0;
    await assert.rejects(fetchProfilePlan(id(4)));
  } finally { globalThis.fetch = originalFetch; }
});

test("draft GET restores the exact saved versions, focus and selections", async () => {
  const value = draft();
  globalThis.fetch = async (url, init) => {
    assert.equal(String(url), `http://127.0.0.1:8000/v1/interview-preparation-plans/${id(1)}`);
    assert.equal(init?.method, undefined);
    return Response.json(value);
  };
  try { assert.deepEqual(await fetchPreparationPlan(id(1)), value); }
  finally { globalThis.fetch = originalFetch; }
});

test("draft parsing rejects malformed or inconsistent saved data", async () => {
  const mutations: Array<(d: any) => void> = [
    (d) => { d.id = id(7); }, (d) => { d.snapshot.role.id = "bad"; },
    (d) => { d.snapshot.profile.version_id = "bad"; },
    (d) => { d.snapshot.profile.sha256 = "bad"; },
    (d) => { d.snapshot.role.revision = 0; }, (d) => { d.created_at = "bad"; },
    (d) => { d.snapshot.deliverables = []; },
    (d) => { d.snapshot.deliverables = ["gap_report", "gap_report"]; },
    (d) => { d.snapshot.deliverables = ["unrecognized"]; },
    (d) => { d.snapshot.time_budget_seconds = 900; },
    (d) => { d.snapshot.preparation_focus[0].related_background = []; },
    (d) => { d.snapshot.preparation_focus[0].status = "verified"; },
    (d) => { d.snapshot.preparation_focus[0].related_background[0].title = 5; },
    (d) => { d.snapshot.generation.external_processing = true; },
    (d) => { d.snapshot.generation.interpretation = "verified"; },
  ];
  try {
    for (const mutate of mutations) {
      const value = draft(); mutate(value);
      globalThis.fetch = async () => Response.json(value);
      await assert.rejects(fetchPreparationPlan(id(1)));
    }
  } finally { globalThis.fetch = originalFetch; }
});

test("private historical drafts with cleared links keep no background matches", async () => {
  const value = draft();
  const privacy = { use_personal_background: false, use_saved_sources: false };
  Object.assign(value.snapshot, { privacy });
  globalThis.fetch = async () => Response.json(value);
  try {
    await assert.rejects(fetchPreparationPlan(id(1)));
    Object.assign(value.snapshot, { schema_version: "interview-preparation-plan-v2", decisions_sha256: digest });
    Object.assign(value.snapshot.preparation_focus[0]!, {
      related_background: [], self_report_status: "no_experience", skip_background_question: true,
    });
    const result = await fetchPreparationPlan(id(1));
    assert.equal(result.snapshot.preparation_focus[0]?.status, "not_mentioned");
    assert.equal(result.snapshot.preparation_focus[0]?.self_report_status, undefined);
    assert.ok(!("skip_background_question" in result.snapshot.preparation_focus[0]!));
    Object.assign(value.snapshot, { followup_answers: [{ line: 1, answer: "本次明确补充的项目" }] });
    const followup = await fetchPreparationPlan(id(1));
    assert.equal(followup.snapshot.preparation_focus[0]?.self_report_status, "has_experience");
    assert.deepEqual(result.snapshot.privacy, privacy);
    assert.equal(result.digest, digest);
  } finally { globalThis.fetch = originalFetch; }
});

test("draft create verifies returned role/profile hashes against the submitted version", async () => {
  const value = draft();
  const input = { request_id: id(9), role_id: id(2), role_revision: 2, role_sha256: digest,
    profile_revision: 4, profile_sha256: digest, deliverables: ["gap_report", "interview_checklist"] as ("gap_report" | "interview_checklist")[],
    time_budget_seconds: 600 as const };
  try {
    for (const key of ["role", "profile"] as const) {
      const bad = structuredClone(value); bad.snapshot[key].sha256 = "b".repeat(64);
      globalThis.fetch = async () => Response.json(bad);
      await assert.rejects(createPreparationPlan(input), /版本/);
    }
  } finally { globalThis.fetch = originalFetch; }
});

test("conversion sends only the draft digest and retains every bound field on reload", async () => {
  const plan = boundPlan();
  const requests: Request[] = [];
  globalThis.fetch = async (url, init) => { requests.push(new Request(url, init)); return Response.json(plan); };
  try {
    assert.deepEqual(await convertPreparationPlan(id(1), digest), plan);
    assert.equal(requests[0]?.url, `http://127.0.0.1:8000/v1/interview-preparation-plans/${id(1)}/research-plan`);
    assert.equal(requests[0]?.method, "POST");
    assert.deepEqual(await requests[0]?.json(), { digest });
    assert.deepEqual(await fetchProfilePlan(id(4)), plan);
    assert.equal(requests[1]?.method, "GET");
  } finally { globalThis.fetch = originalFetch; }
});

test("基础方案仅在用户明确选择时请求使用已有资料", async () => {
  const plan = boundPlan();
  globalThis.fetch = async (url, init) => {
    const request = new Request(url, init);
    assert.deepEqual(await request.json(), { digest, use_model: false });
    return Response.json(plan);
  };
  try {
    assert.deepEqual(await convertPreparationPlan(id(1), digest, false), plan);
  } finally { globalThis.fetch = originalFetch; }
});

test("bound plans reject changed identity, duration, sources, or malformed selection metadata", async () => {
  const mutations: Array<(p: any) => void> = [
    (p) => { p.task_id = "javascript:invalid"; }, (p) => { delete p.snapshot.preparation; },
    (p) => { p.snapshot.preparation.draft_id = id(8); }, (p) => { p.snapshot.preparation.draft_digest = "b".repeat(64); },
    (p) => { p.snapshot.preparation.retrieval_strategy = "hybrid"; },
    (p) => { p.snapshot.preparation.role_revision = 0; },
    (p) => { p.snapshot.preparation.profile_version_id = "bad"; },
    (p) => { p.snapshot.preparation.deliverables = ["gap_report", "gap_report"]; },
    (p) => { p.snapshot.preparation.deliverables = ["made_up"]; },
    (p) => { p.snapshot.preparation.time_budget_seconds = 1200; },
    (p) => { p.snapshot.preparation.source_version_ids = []; },
    (p) => { p.snapshot.preparation.source_version_ids = [id(6), id(6)]; },
    (p) => { p.snapshot.preparation.source_version_ids = ["not-a-uuid"]; },
    (p) => { p.snapshot.plan.content.source_urls = ["another"]; },
    (p) => { p.snapshot.plan.content.budget = { ...p.snapshot.plan.content.budget, max_results: 2 }; },
  ];
  try {
    for (const mutate of mutations) {
      const plan = boundPlan(); mutate(plan); globalThis.fetch = async () => Response.json(plan);
      await assert.rejects(convertPreparationPlan(id(1), digest), /Invalid response/);
    }
  } finally { globalThis.fetch = originalFetch; }
});

test("bound plans accept the thirty-minute preparation limit exposed in settings", async () => {
  const plan = boundPlan();
  plan.snapshot.request.budget.timeout_seconds = 1800;
  plan.snapshot.plan.content.budget.timeout_seconds = 1800;
  plan.snapshot.preparation!.time_budget_seconds = 1800;
  globalThis.fetch = async () => Response.json(plan);
  try {
    assert.equal((await fetchProfilePlan(id(4))).snapshot.preparation!.time_budget_seconds, 1800);
  } finally { globalThis.fetch = originalFetch; }
});

test("conversion preserves safe error codes, hides response content and handles non-JSON failures", async () => {
  try {
    globalThis.fetch = async () => Response.json({ error: { code: "NO_RELEVANT_PUBLISHED_SOURCE", message: "private" } }, { status: 422 });
    await assert.rejects(convertPreparationPlan(id(1), digest), (e: unknown) =>
      e instanceof ApiError && e.status === 422 && e.code === "NO_RELEVANT_PUBLISHED_SOURCE" && !e.message.includes("private"));
    for (const response of [Response.json({ error: { code: "<unsafe>" } }, { status: 502 }), new Response("unavailable", { status: 503 })]) {
      globalThis.fetch = async () => response;
      await assert.rejects(convertPreparationPlan(id(1), digest), (e: unknown) => e instanceof ApiError && e.code === null);
    }
  } finally { globalThis.fetch = originalFetch; }
});
