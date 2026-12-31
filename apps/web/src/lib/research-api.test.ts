import assert from "node:assert/strict";
import test from "node:test";
import {
  ApiError, createResearchTask, fetchResearchReport, fetchResearchStatus, resolveRequestIdentity,
  createProfilePlan, fetchProfilePlan, fetchResearchPlan, reviseProfilePlan, decideProfilePlan, resolvePlanIdentity,
  closeResearchTask,
  type ProfileInput, type ProfilePlan,
} from "./research-api.ts";

const originalFetch = globalThis.fetch;

test("creates an idempotent task request with the stable UUID and goal", async () => {
  let request: Request | undefined;
  globalThis.fetch = async (input, init) => {
    request = new Request(input, init);
    return Response.json({ task_id: "task-1", run_id: "run-1", generation: 2 }, { status: 201 });
  };
  try {
    const sourceUrls = ["https://raw.githubusercontent.com/langchain-ai/langgraph/0123456789abcdef0123456789abcdef01234567/README.md"];
    assert.deepEqual(await createResearchTask("task-1", "Research goal", sourceUrls), {
      task_id: "task-1", run_id: "run-1", generation: 2,
    });
    assert.equal(request?.url, "http://127.0.0.1:8000/v1/research-tasks");
    assert.equal(request?.headers.get("origin"), null);
    assert.deepEqual(await request?.json(), { task_id: "task-1", goal: "Research goal", source_urls: sourceUrls });
  } finally { globalThis.fetch = originalFetch; }
});

test("validates task status and keeps service state fields", async () => {
  globalThis.fetch = async () => Response.json({ id: "task-1", goal: "goal", status: "running",
    current_run_id: "run-1", version: 3, cancel_requested: false, pause_requested: false,
    generation: 1, run_status: "running", error_code: null, delivery_recovery: {
      status: "scheduled", attempts: 2, limit: 5, last_attempt_at: "2026-11-08T09:00:00Z",
    } });
  try {
    const running = await fetchResearchStatus("task-1");
    assert.equal(running.status, "running");
    assert.deepEqual(running.delivery_recovery, {
      status: "scheduled", attempts: 2, limit: 5, last_attempt_at: "2026-11-08T09:00:00Z",
    });
    globalThis.fetch = async () => Response.json({ id: "task-1", goal: "goal", status: "unknown-new-state" });
    await assert.rejects(fetchResearchStatus("task-1"), /Invalid response/);
    globalThis.fetch = async () => Response.json({ id: "task-1", goal: "goal", status: "reconciling",
      current_run_id: "run-1", version: 4, cancel_requested: false, pause_requested: false,
      generation: 1, run_status: "reconciling", error_code: "model_result_unknown", delivery_recovery: null });
    const reconciling = await fetchResearchStatus("task-1");
    assert.equal(reconciling.status, "reconciling");
    assert.equal(reconciling.run_status, "reconciling");
    assert.equal(reconciling.error_code, "model_result_unknown");
    globalThis.fetch = async () => Response.json({ id: "task-1", goal: "goal", status: "running",
      current_run_id: "run-1", version: 3, cancel_requested: false, pause_requested: false,
      generation: 1, run_status: "running", error_code: null, delivery_recovery: {
        status: "unsafe", attempts: -1, limit: 0, last_attempt_at: "bad",
      } });
    await assert.rejects(fetchResearchStatus("task-1"), /Invalid response/);
  } finally { globalThis.fetch = originalFetch; }
});

test("retries keep the original UUID and goal; changed or explicitly new requests get a fresh UUID", () => {
  const previous = { taskId: "task-old", goal: "original goal", sourceUrls: ["source-a"] };
  let next = 0;
  const createId = () => `task-new-${++next}`;

  assert.deepEqual(resolveRequestIdentity(previous, "original goal", ["source-a"], createId), previous);
  assert.deepEqual(resolveRequestIdentity(previous, "changed goal", ["source-a"], createId), {
    taskId: "task-new-1", goal: "changed goal", sourceUrls: ["source-a"],
  });
  assert.deepEqual(resolveRequestIdentity(previous, "original goal", ["source-b"], createId), {
    taskId: "task-new-2", goal: "original goal", sourceUrls: ["source-b"],
  });
  assert.deepEqual(resolveRequestIdentity(previous, "original goal", ["source-a"], createId, "new"), {
    taskId: "task-new-3", goal: "original goal", sourceUrls: ["source-a"],
  });
});

test("default UUID generation creates a valid identity for a changed goal", () => {
  const previous = { taskId: crypto.randomUUID(), goal: "original goal", sourceUrls: ["source-a"] };
  const next = resolveRequestIdentity(previous, "changed goal", ["source-a"]);

  assert.match(next.taskId, /^[0-9a-f]{8}-[0-9a-f]{4}-[1-8][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/i);
  assert.notEqual(next.taskId, previous.taskId);
  assert.equal(next.goal, "changed goal");
});

test("validates report claims, citations and untrusted text as data", async () => {
  globalThis.fetch = async () => Response.json({ body_json: { schema_version: "research-report-v1",
    adapter: "deterministic-copy-v1", goal: "goal",
    claims: [{ id: "claim-1", type: "fact", review_status: "verified", text: "<script>text</script>", citation_ids: ["chunk-1"] }],
    unknowns: ["not known"] }, citations: [{ claim_id: "claim-1", ordinal: 0, source_id: "source-1", source_version_id: "version-1",
      chunk_id: "chunk-1", quote: "quoted source", locator_json: { line: 3 } }] });
  try {
    const report = await fetchResearchReport("task-1");
    assert.equal(report.body_json.claims[0]?.text, "<script>text</script>");
    assert.equal(report.citations[0]?.locator_json.line, 3);
    globalThis.fetch = async () => Response.json({ body_json: {}, citations: [] });
    await assert.rejects(fetchResearchReport("task-1"), /Invalid response/);
  } finally { globalThis.fetch = originalFetch; }
});

test("maps HTTP failures without exposing their response body", async () => {
  globalThis.fetch = async () => Response.json({ error: { message: "private detail" } }, { status: 409 });
  try {
    await assert.rejects(createResearchTask("task-1", "goal", ["source"]), (error: unknown) => {
      assert.ok(error instanceof ApiError);
      assert.equal(error.status, 409);
      assert.equal(error.message.includes("private detail"), false);
      return true;
    });
  } finally { globalThis.fetch = originalFetch; }
});

function samplePlan(): ProfilePlan {
  const budget = { max_rounds: 1, max_results: 3, timeout_seconds: 100 };
  return { task_id: "task-1", run_id: "run-1", generation: 1, task_status: "waiting_user", digest: "a".repeat(64),
    snapshot: { schema_version: "profile-plan-v1", request: { goal: "合成目标",
      profile: [{ statement: "合成经历", evidence_status: "self_reported", excerpt: "合成经历原文" }],
      job: { title: "合成岗位", text: "<script>岗位原文</script>", origin: "user_pasted_text" },
      source_urls: ["https://raw.githubusercontent.com/langchain-ai/langgraph/" + "a".repeat(40) + "/README.md"], budget },
      plan: { revision: 1, status: "pending_confirmation", content: {
        research_questions: ["研究问题"], gap_questions: ["尚缺证据"], source_urls: ["source"], budget } } } };
}

test("profile requests preserve exact input for retry, changed facts/JD/budget or new intent use a fresh UUID", () => {
  const input = samplePlan().snapshot.request;
  let n = 0;
  const id = () => `task-${++n}`;
  const previous = resolvePlanIdentity(null, input, id);
  assert.equal(resolvePlanIdentity(previous, structuredClone(input), id), previous);
  for (const change of [
    (i: ProfileInput) => { i.profile[0]!.statement = "不同经历"; },
    (i: ProfileInput) => { i.job.text = "不同岗位"; },
    (i: ProfileInput) => { i.budget.max_results = 4; },
    (i: ProfileInput) => { i.source_urls = ["different"]; },
  ]) {
    const changed = structuredClone(input); change(changed);
    assert.notEqual(resolvePlanIdentity(previous, changed, id).taskId, previous.taskId);
  }
  assert.notEqual(resolvePlanIdentity(null, input, id).taskId, previous.taskId);
  assert.equal(n, 6);
});

test("create, reload, revise, confirm and reject use versioned plan contracts", async () => {
  const sample = samplePlan();
  const requests: Request[] = [];
  globalThis.fetch = async (url, init) => {
    requests.push(new Request(url, init));
    return Response.json(sample);
  };
  try {
    assert.deepEqual(await createProfilePlan("task-1", sample.snapshot.request), sample);
    assert.equal(requests[0]?.url, "http://127.0.0.1:8000/v1/research-plans");
    assert.deepEqual(await requests[0]?.json(), { task_id: "task-1", input: sample.snapshot.request });
    assert.equal((await fetchProfilePlan("task/1")).snapshot.request.job.text, "<script>岗位原文</script>");
    assert.match(requests[1]!.url, /task%2F1\/plan$/);
    assert.equal(requests[1]?.method, "GET");
    await reviseProfilePlan("task-1", 1, sample.snapshot.plan.content);
    assert.deepEqual(await requests[2]?.json(), { revision: 1, content: sample.snapshot.plan.content });
    for (const decision of ["confirmed", "rejected"] as const) {
      sample.snapshot.plan.status = decision;
      sample.task_status = decision === "confirmed" ? "queued" : "cancelled";
      const result = await decideProfilePlan("task-1", 1, sample.digest, decision);
      assert.equal(result.snapshot.plan.status, decision);
      const request = requests.at(-1)!;
      assert.match(request.url, /\/plan\/decision$/);
      assert.equal(request.method, "POST");
      assert.equal(request.headers.get("origin"), null);
      assert.deepEqual(await request.json(), { revision: 1, digest: sample.digest, decision });
    }
  } finally { globalThis.fetch = originalFetch; }
});

test("the shared plan route keeps v1 documents on the v1 contract", async () => {
  const plan = samplePlan();
  globalThis.fetch = async (url, init) => {
    assert.equal(String(url), "http://127.0.0.1:8000/v1/research-tasks/task-1/plan");
    assert.equal(init?.method, undefined);
    return Response.json(plan);
  };
  try {
    const parsed = await fetchResearchPlan("task-1");
    assert.equal(parsed.snapshot.schema_version, "profile-plan-v1");
    assert.deepEqual(parsed, plan);
  } finally { globalThis.fetch = originalFetch; }
});

test("reload validates all history versions and refuses malformed plan responses", async () => {
  const plan = samplePlan();
  plan.history = [structuredClone(plan.snapshot.plan)];
  globalThis.fetch = async () => Response.json(plan);
  try {
    assert.deepEqual((await fetchProfilePlan("task-1")).history, plan.history);
    const invalid: Array<(p: Record<string, any>) => void> = [
      (p) => { p.digest = "bad"; },
      (p) => { p.snapshot.schema_version = "unknown"; },
      (p) => { p.task_status = "unknown"; },
      (p) => { p.snapshot.plan.status = "unknown"; },
      (p) => { p.snapshot.plan.revision = "2"; },
      (p) => { p.snapshot.plan.content.research_questions = []; },
      (p) => { p.snapshot.plan.content.budget.max_rounds = 2; },
      (p) => { p.snapshot.request.profile[0].evidence_status = "verified"; },
      (p) => { p.snapshot.request.job.origin = "url_fetched"; },
      (p) => { p.history[0].revision = 0; },
    ];
    for (const mutate of invalid) {
      const copy = structuredClone(plan); mutate(copy);
      globalThis.fetch = async () => Response.json(copy);
      await assert.rejects(fetchProfilePlan("task-1"), /Invalid response/);
    }
  } finally { globalThis.fetch = originalFetch; }
});

test("waiting_user is a valid task state; HTTP version conflicts keep private response details hidden", async () => {
  globalThis.fetch = async () => Response.json({ id: "task-1", goal: "synthetic", status: "waiting_user",
    current_run_id: "run-1", version: 1, cancel_requested: false, pause_requested: false,
      generation: 1, run_status: "waiting_user", error_code: null, delivery_recovery: null });
  try {
    assert.equal((await fetchResearchStatus("task-1")).status, "waiting_user");
    for (const status of [403, 404, 409, 422]) {
      globalThis.fetch = async () => Response.json({ error: { message: "private detail" } }, { status });
      await assert.rejects(decideProfilePlan("task-1", 1, "a".repeat(64), "confirmed"), (error: unknown) => {
        assert.ok(error instanceof ApiError);
        assert.equal(error.status, status);
        assert.equal(error.message.includes("private"), false);
        return true;
      });
    }
  } finally { globalThis.fetch = originalFetch; }
});

test("closing a reconciling task posts the expected version", async () => {
  let request: Request | undefined;
  globalThis.fetch = async (input, init) => {
    request = new Request(input, init);
    return new Response(null, { status: 204 });
  };
  try {
    await closeResearchTask("task-1", 7);
    assert.equal(request?.method, "POST");
    assert.equal(request?.url, "http://127.0.0.1:8000/v1/research-tasks/task-1/close");
    assert.deepEqual(await request?.json(), { expected_version: 7 });
    await assert.rejects(closeResearchTask("task-1", 0), /Invalid task version/);
  } finally { globalThis.fetch = originalFetch; }
});
