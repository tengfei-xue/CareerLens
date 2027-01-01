/**
 * Deterministic Web contract for the owner-bound v2 plan read route.
 *
 * The status/plan JSON below is synthetic but mirrors the FastAPI response
 * shape. This test verifies task-ID restoration order, strict parsing, static
 * read-only rendering, v1/non-v2 unavailable handling, and the absence of
 * write requests. It is not a browser, real-HTTP or Web-to-DB test.
 */
import assert from "node:assert/strict";
import test from "node:test";
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import ModelPlanView from "./model-plan-view.ts";
import { MODEL_ROUTES, providerLabel } from "./model-providers.ts";
import { decideModelPlan, fetchModelPlan, fetchResearchPlan, fetchResearchReport, fetchResearchStatus } from "./research-api.ts";
import { fetchTaskProgress } from "./task-polling.ts";
import { assertPreparationDraft, confirmationStillUnknown } from "./preparation-setup.ts";
import type { PreparationPlanReceipt } from "./roles-api.ts";

const TASK_ID = "5b0c1f10-0001-4d01-8a01-000000000001";
const RUN_ID = "5b0c1f10-0002-4d01-8a01-000000000002";
const ACCOUNT_ID = "5b0c1f10-0003-4d01-8a01-000000000003";
const DIGEST = "a".repeat(64);
const PRICING_DIGEST = "b".repeat(64);
const AUTHORIZATION_DIGEST = "c".repeat(64);
const CONFIG_DIGEST = "d".repeat(64);
const EVIDENCE_DIGEST = "e".repeat(64);
const STATUS_URL = `http://127.0.0.1:8000/v1/research-tasks/${TASK_ID}`;
const PLAN_URL = `${STATUS_URL}/model-plan`;
const DECISION_URL = `${PLAN_URL}/decision`;
const REPORT_URL = `${STATUS_URL}/report`;
const originalFetch = globalThis.fetch;

type Json = { [key: string]: any };
type FetchCall = { url: string; method: string; body: BodyInit | null | undefined };

function taskStatus(status: "waiting_user" | "succeeded" | "partial" = "waiting_user"): Json {
  return {
    id: TASK_ID,
    goal: "Synthetic LangGraph plan",
    status,
    current_run_id: RUN_ID,
    version: 1,
    cancel_requested: false,
    pause_requested: false,
    generation: 1,
    run_status: status,
    error_code: null,
    delivery_recovery: null,
  };
}

function v2Plan(taskStatus: "waiting_user" | "succeeded" | "partial" = "waiting_user", personalized = false): Json {
  const planStatus = taskStatus === "waiting_user" ? "pending_confirmation" : "confirmed";
  return {
    task_id: TASK_ID,
    run_id: RUN_ID,
    generation: 1,
    task_status: taskStatus,
    run_status: taskStatus,
    revision: 1,
    plan_status: planStatus,
    digest: DIGEST,
    api_key: "must-not-render-api-key",
    snapshot: {
      schema_version: "profile-plan-v2",
      request: {
        goal: "Synthetic LangGraph plan",
        profile: [{
          statement: "Synthetic profile fact",
          evidence_status: "self_reported",
          excerpt: "Synthetic profile fact",
        }],
        job: {
          title: "Synthetic engineer",
          text: "Synthetic pasted job description",
          origin: "user_pasted_text",
        },
        source_urls: [
          "https://raw.githubusercontent.com/langchain-ai/langgraph/0123456789abcdef0123456789abcdef01234567/README.md",
        ],
        budget: { max_rounds: 1, max_results: 3, timeout_seconds: personalized ? 600 : 120 },
      },
      plan: {
        revision: 1,
        status: planStatus,
        content: {
          research_questions: ["Which runtime concepts are documented?"],
          gap_questions: ["Which claims need stronger evidence?"],
          source_urls: [
            "https://raw.githubusercontent.com/langchain-ai/langgraph/0123456789abcdef0123456789abcdef01234567/README.md",
          ],
          budget: { max_rounds: 1, max_results: 3, timeout_seconds: personalized ? 600 : 120 },
        },
        model_consent: {
          consent_version: "model-consent-v1",
          purpose: "bounded_job_report",
          data_categories: [
            "profile_facts",
            "job_description",
            "research_questions",
            "sealed_source_evidence",
          ],
          processing: {
            provider: "deepseek",
            model: "deepseek-flash",
            endpoint_id: "deepseek-beta-chat-completions",
            graph_version: "research-model-v2",
            payload_version: personalized ? "preparation-report-payload-v3" : "profile-report-payload-v2",
            adapter_version: personalized ? "deepseek-strict-preparation-report-v3" : "deepseek-strict-profile-report-v2",
            report_schema: "research-report-v1",
          },
          limits: {
            request_limit: 1,
            input_ceiling: 1000,
            output_ceiling: 200,
            payload_bytes: 4096,
            response_bytes: 8192,
            network_deadline_seconds: 30,
          },
          pricing: {
            pricing_version: "pricing-v1",
            pricing_sha256: PRICING_DIGEST,
            currency: "CNY",
            input_micro_per_million: 2000000,
            output_micro_per_million: 8000000,
            fixed_micro: 1000,
            rounding_rule: "ceil_total_v1",
            upper_bound_evidence_sha256: EVIDENCE_DIGEST,
            billing_output_ceiling: 300,
          },
          authorization: {
            account_id: ACCOUNT_ID,
            authorization_version: "authorization-v1",
            authorization_digest: AUTHORIZATION_DIGEST,
            bearer_token: "must-not-render-bearer-token",
          },
          quota: {
            request_limit: 1,
            input_token_limit: 2000,
            output_token_limit: 400,
            cost_limit_micro: 5000000,
          },
          valid_from: "2026-10-27T00:00:00Z",
          expires_at: "2026-10-28T00:00:00Z",
          config_digest: CONFIG_DIGEST,
        },
      },
      ...(personalized ? { preparation: { retrieval_strategy: "published-keyword-v1", draft_id: TASK_ID, draft_digest: DIGEST,
        role_id: RUN_ID, role_revision: 2, profile_version_id: ACCOUNT_ID, profile_revision: 3,
        deliverables: ["gap_report", "interview_checklist"], time_budget_seconds: 600,
        source_version_ids: ["5b0c1f10-0004-4d01-8a01-000000000004"], background_fragments_total: 1 } } : {}),
    },
    history: [{
      seq: 1,
      event_type: `plan_${planStatus}`,
      payload: { plan_revision: 1, plan_digest: DIGEST, status: planStatus },
      created_at: "2026-10-27T00:00:01Z",
    }],
  };
}

function report(): Json {
  return {
    body_json: {
      schema_version: "research-report-v1",
      adapter: "deterministic-copy-v1",
      goal: "Synthetic LangGraph plan",
      claims: [],
      unknowns: [],
    },
    citations: [],
  };
}

function v5BatchesPlan(): Json {
  const plan = v2Plan("waiting_user", true);
  Object.assign(plan.snapshot.plan.model_consent.processing, {
    payload_version: "preparation-report-payload-v5",
    adapter_version: "deepseek-strict-preparation-report-v5",
  });
  const firstQuestion = {
    id: "a".repeat(24), requirement_line: 1, requirement: "Checkpoint recovery",
    prompt: "Describe your experience.", reason: "background_not_mentioned", can_skip: true,
  };
  const secondQuestion = {
    ...firstQuestion, id: "b".repeat(24), prompt: "What did you do?",
    reason: "background_follow_up",
  };
  plan.snapshot.answer_batches = [
    { schema_version: "preparation-answer-batch-v1", batch_no: 1, round_id: TASK_ID,
      questions_digest: DIGEST, answers_digest: DIGEST, questions: [firstQuestion],
      answers: [{ question_id: firstQuestion.id, status: "has_experience", detail: "Synthetic exercise" }] },
    { schema_version: "preparation-answer-batch-v1", batch_no: 2, round_id: RUN_ID,
      questions_digest: DIGEST, answers_digest: DIGEST, questions: [secondQuestion],
      answers: [{ question_id: secondQuestion.id, status: "has_experience", detail: "Built recovery flow" }] },
  ];
  return plan;
}

async function withRoutes(
  routes: Record<string, { body: unknown; status?: number }>,
  run: (calls: FetchCall[]) => Promise<void>,
): Promise<void> {
  const calls: FetchCall[] = [];
  globalThis.fetch = async (input, init) => {
    const url = String(input);
    calls.push({ url, method: init?.method ?? "GET", body: init?.body });
    const route = routes[url];
    if (!route) throw new Error(`Unexpected fetch: ${url}`);
    return Response.json(route.body, { status: route.status ?? 200 });
  };
  try {
    await run(calls);
  } finally {
    globalThis.fetch = originalFetch;
  }
}

test("task restoration reads status then v2 plan and renders only persisted review data", async () => {
  await withRoutes({
    [STATUS_URL]: { body: taskStatus() },
    [PLAN_URL]: { body: v2Plan() },
  }, async (calls) => {
    const progress = await fetchTaskProgress(TASK_ID, {
      loadStatus: fetchResearchStatus,
      loadPlan: fetchModelPlan,
      loadReport: fetchResearchReport,
      includePlan: true,
    });
    assert.equal(progress.status.status, "waiting_user");
    assert.equal(progress.terminal, false);
    assert.equal(progress.plan?.kind, "available");
    if (progress.plan?.kind !== "available") throw new Error("expected v2 plan");
    const plan = progress.plan.plan;
    assert.equal(plan.snapshot.schema_version, "profile-plan-v2");
    assert.equal(plan.revision, 1);
    assert.equal(plan.plan_status, "pending_confirmation");
    assert.equal(plan.snapshot.plan.model_consent.limits.request_limit, 1);
    assert.equal(plan.snapshot.plan.model_consent.quota.cost_limit_micro, 5000000);
    assert.equal(JSON.stringify(plan).includes("must-not-render"), false);

    const markup = renderToStaticMarkup(createElement(ModelPlanView, { plan }));
    for (const expected of [
      "方案审阅", "待确认", "Synthetic LangGraph plan", "Synthetic profile fact",
      "Synthetic engineer", "Synthetic pasted job description", "Which runtime concepts are documented?",
      "Which claims need stronger evidence?", "个人经历与资料", "岗位原文", "研究问题", "封存来源证据",
      "这次会怎么处理你的数据", "模型与费用", "deepseek", "deepseek-flash", "最多调用", "费用上限", "¥5", "有效期",
    ]) assert.ok(markup.includes(expected), expected);
    assert.ok(markup.includes("本页只供核对方案内容"));
    assert.equal(markup.includes("must-not-render"), false);
    assert.equal(markup.includes("<button"), false);
    // 内部标识与运行计数不承担决策价值，不应出现在审阅页。
    for (const absent of [DIGEST, PRICING_DIGEST, AUTHORIZATION_DIGEST, CONFIG_DIGEST, ACCOUNT_ID,
      "任务状态", "运行状态", "运行次数", "计划摘要", "价格版本", "价格摘要", "授权账户", "授权摘要",
      "配置摘要", "输入 token 上限", "请求字节上限", "版本事件"]) {
      assert.equal(markup.includes(absent), false, absent);
    }
    assert.equal(markup.includes("<form"), false);

    assert.deepEqual(calls.map((call) => call.url), [STATUS_URL, PLAN_URL]);
    assert.ok(calls.every((call) => call.method === "GET"));
    assert.ok(calls.every((call) => call.body === undefined || call.body === null));
  });
});

test("the shared plan route parses v2 documents returned by schema dispatch", async () => {
  const plan = v2Plan();
  await withRoutes({ [`${STATUS_URL}/plan`]: { body: plan } }, async (calls) => {
    const parsed = await fetchResearchPlan(TASK_ID);
    assert.equal(parsed.snapshot.schema_version, "profile-plan-v2");
    assert.equal(parsed.digest, DIGEST);
    assert.equal(parsed.snapshot.plan.model_consent.processing.provider, "deepseek");
    assert.deepEqual(calls.map((call) => call.url), [`${STATUS_URL}/plan`]);
    assert.equal(calls[0]?.method, "GET");
  });
});

test("preparation adapter requires its frozen binding and explicit model consent", async () => {
  const plan = v2Plan("waiting_user", true);
  await withRoutes({ [PLAN_URL]: { body: plan } }, async (calls) => {
    const parsed = await fetchModelPlan(TASK_ID);
    assert.equal(parsed.snapshot.preparation?.deliverables[0], "gap_report");
    const binding = parsed.snapshot.preparation!;
    const saved: PreparationPlanReceipt = { id: binding.draft_id, digest: binding.draft_digest,
      created_at: "2026-10-27T00:00:00Z", snapshot: { schema_version: "interview-preparation-plan-v1",
        role: { id: binding.role_id, revision: binding.role_revision, sha256: DIGEST, company: null,
          title: parsed.snapshot.request.job.title, description: parsed.snapshot.request.job.text },
        profile: { version_id: binding.profile_version_id, revision: binding.profile_revision, sha256: DIGEST },
        preparation_focus: [], deliverables: binding.deliverables, time_budget_seconds: binding.time_budget_seconds,
        generation: { kind: "deterministic_saved_text_comparison", external_processing: false, interpretation: "not_mentioned_means_unknown" } } };
    assert.doesNotThrow(() => assertPreparationDraft(parsed, saved));
    const changed = structuredClone(saved); changed.snapshot.profile.revision++;
    assert.throws(() => assertPreparationDraft(parsed, changed), /版本不一致/);
    const attempt = { revision: parsed.snapshot.plan.revision, digest: parsed.digest };
    assert.equal(confirmationStillUnknown(attempt, parsed), true);
    const done = structuredClone(parsed); done.snapshot.plan.status = "confirmed";
    assert.equal(confirmationStillUnknown(attempt, done), false);
    const revised = structuredClone(parsed); revised.digest = "f".repeat(64);
    assert.equal(confirmationStillUnknown(attempt, revised), false);
    const markup = renderToStaticMarkup(createElement(ModelPlanView, { plan: parsed }));
    assert.ok(markup.includes("Synthetic engineer"));
    assert.equal(markup.includes("<button"), false);
    assert.deepEqual(calls.map((call) => call.method), ["GET"]);
  });
  const invalid = v2Plan("waiting_user", true);
  delete invalid.snapshot.preparation;
  globalThis.fetch = async () => Response.json(invalid);
  try { await assert.rejects(fetchModelPlan(TASK_ID), /Invalid response/); }
  finally { globalThis.fetch = originalFetch; }
});

test("model plan accepts a configured per-run request limit above one", async () => {
  const plan = v2Plan();
  plan.snapshot.plan.model_consent.limits.request_limit = 2;
  plan.snapshot.plan.model_consent.quota.request_limit = 2;
  await withRoutes({ [PLAN_URL]: { body: plan } }, async () => {
    const parsed = await fetchModelPlan(TASK_ID);
    assert.equal(parsed.snapshot.plan.model_consent.limits.request_limit, 2);
    assert.equal(parsed.snapshot.plan.model_consent.quota.request_limit, 2);
  });
});

test("the revised model plan displays only answers bound to its frozen questions", async () => {
  const plan = v2Plan("waiting_user", true);
  Object.assign(plan.snapshot.plan.model_consent.processing, {
    payload_version: "preparation-report-payload-v4", adapter_version: "deepseek-strict-preparation-report-v4",
  });
  const question = { id: "a".repeat(24), requirement_line: 1, requirement: "Checkpoint recovery", prompt: "Describe your experience.", reason: "background_not_mentioned", can_skip: true };
  const answer = { question_id: question.id, status: "has_experience", detail: "Synthetic exercise" };
  plan.snapshot.answer_round = { schema_version: "preparation-answer-round-v1", round_id: TASK_ID,
    questions_digest: DIGEST, answers_digest: DIGEST, questions: [question], answers: [answer] };
  globalThis.fetch = async () => Response.json(plan);
  try {
    assert.deepEqual((await fetchModelPlan(TASK_ID)).snapshot.answer_round, { questions: [question], answers: [answer] });
    plan.snapshot.answer_round.answers = [];
    await assert.rejects(fetchModelPlan(TASK_ID), /Invalid answer/);
  } finally { globalThis.fetch = originalFetch; }
});

test("model plan confirmation sends only reviewed revision and digest", async () => {
  const confirmed = v2Plan("succeeded");
  const calls: FetchCall[] = [];
  globalThis.fetch = async (input, init) => {
    calls.push({ url: String(input), method: init?.method ?? "GET", body: init?.body });
    return Response.json(confirmed);
  };
  try {
    await decideModelPlan(TASK_ID, 1, DIGEST, "confirmed");
    assert.equal(calls[0]?.url, DECISION_URL);
    assert.equal(calls[0]?.method, "POST");
    assert.deepEqual(JSON.parse(String(calls[0]?.body)), { revision: 1, digest: DIGEST, decision: "confirmed" });
  } finally { globalThis.fetch = originalFetch; }
});
test("succeeded and partial tasks read status, plan and report in that order", async () => {
  for (const status of ["succeeded", "partial"] as const) {
    await withRoutes({
      [STATUS_URL]: { body: taskStatus(status) },
      [PLAN_URL]: { body: v2Plan(status) },
      [REPORT_URL]: { body: report() },
    }, async (calls) => {
      const progress = await fetchTaskProgress(TASK_ID, {
        loadStatus: fetchResearchStatus,
        loadPlan: fetchModelPlan,
        loadReport: fetchResearchReport,
        includePlan: true,
      });
      assert.equal(progress.status.status, status);
      assert.equal(progress.terminal, true);
      assert.equal(progress.plan?.kind, "available");
      assert.ok(progress.report);
      assert.deepEqual(calls.map((call) => call.url), [STATUS_URL, PLAN_URL, REPORT_URL]);
      assert.ok(calls.every((call) => call.method === "GET"));
      assert.ok(calls.every((call) => call.body === undefined || call.body === null));
    });
  }
});

test("v5 model plans accept ordered answer batches and reject ambiguous bindings", async () => {
  const plan = v5BatchesPlan();
  globalThis.fetch = async () => Response.json(plan);
  try {
    const parsed = await fetchModelPlan(TASK_ID);
    assert.deepEqual(parsed.snapshot.answer_batches?.map((batch) => batch.batch_no), [1, 2]);
    assert.equal(parsed.snapshot.answer_batches?.[1]?.questions[0]?.reason, "background_follow_up");
    assert.equal(parsed.snapshot.answer_round, undefined);
  } finally { globalThis.fetch = originalFetch; }

  const invalid = [
    (value: Json) => { value.snapshot.answer_batches.reverse(); },
    (value: Json) => { value.snapshot.answer_batches[1].answers = []; },
    (value: Json) => { value.snapshot.answer_batches[1].questions[0].requirement_line = 2; },
    (value: Json) => { value.snapshot.answer_round = { schema_version: "preparation-answer-round-v1",
      round_id: TASK_ID, questions_digest: DIGEST, answers_digest: DIGEST,
      questions: value.snapshot.answer_batches[0].questions, answers: value.snapshot.answer_batches[0].answers }; },
    (value: Json) => { value.snapshot.answer_batches = []; },
  ];
  for (const mutate of invalid) {
    const malformed = v5BatchesPlan();
    mutate(malformed);
    globalThis.fetch = async () => Response.json(malformed);
    try { await assert.rejects(fetchModelPlan(TASK_ID), /Invalid answer/); }
    finally { globalThis.fetch = originalFetch; }
  }
  const legacy = v2Plan("waiting_user", true);
  Object.assign(legacy.snapshot.plan.model_consent.processing, {
    payload_version: "preparation-report-payload-v4",
    adapter_version: "deepseek-strict-preparation-report-v4",
  });
  legacy.snapshot.answer_batches = v5BatchesPlan().snapshot.answer_batches;
  globalThis.fetch = async () => Response.json(legacy);
  try { await assert.rejects(fetchModelPlan(TASK_ID), /Invalid answer/); }
  finally { globalThis.fetch = originalFetch; }
});

for (const route of MODEL_ROUTES) {
  test(`v5 consent preserves the registered ${route.provider} route and rejects mixed routing`, async () => {
    const plan = v5BatchesPlan();
    const processing = plan.snapshot.plan.model_consent.processing;
    Object.assign(processing, { provider: route.provider, model: route.model, endpoint_id: route.endpoint_id });
    globalThis.fetch = async () => Response.json(plan);
    try {
      const parsed = await fetchModelPlan(TASK_ID);
      assert.deepEqual(parsed.snapshot.plan.model_consent.processing, processing);
      processing.endpoint_id = MODEL_ROUTES.find((other) => other.provider !== route.provider)!.endpoint_id;
      await assert.rejects(fetchModelPlan(TASK_ID), /Invalid response/);
    } finally { globalThis.fetch = originalFetch; }
  });
}

test("provider labels come from the route registry and fall back to the raw provider", () => {
  assert.equal(providerLabel("qiniu"), "七牛云");
  assert.equal(providerLabel("zhipu"), "智谱");
  assert.equal(providerLabel("unregistered"), "unregistered");
});

test("a non-404 plan failure remains independent from a report failure", async () => {
  const malformedPlan = v2Plan("succeeded");
  malformedPlan.snapshot.plan.model_consent.data_categories = [];
  await withRoutes({
    [STATUS_URL]: { body: taskStatus("succeeded") },
    [PLAN_URL]: { body: malformedPlan },
    [REPORT_URL]: { body: { error: { message: "private report failure" } }, status: 503 },
  }, async (calls) => {
    const progress = await fetchTaskProgress(TASK_ID, {
      loadStatus: fetchResearchStatus,
      loadPlan: fetchModelPlan,
      loadReport: fetchResearchReport,
      includePlan: true,
    });
    assert.equal(progress.status.status, "succeeded");
    assert.equal(progress.terminal, true);
    assert.equal(progress.plan?.kind, "failed");
    assert.ok(progress.plan?.kind === "failed" && progress.plan.error instanceof Error);
    assert.ok(progress.error instanceof Error);
    assert.deepEqual(calls.map((call) => call.url), [STATUS_URL, PLAN_URL, REPORT_URL]);
    assert.ok(calls.every((call) => call.method === "GET"));
    assert.ok(calls.every((call) => call.body === undefined || call.body === null));
  });
});

test("v1 and other non-v2 tasks keep status available while the plan is uniformly unavailable", async () => {
  await withRoutes({
    [STATUS_URL]: { body: taskStatus() },
    [PLAN_URL]: { body: { error: { code: "PLAN_NOT_FOUND", message: "Research plan not found" } }, status: 404 },
  }, async (calls) => {
    const progress = await fetchTaskProgress(TASK_ID, {
      loadStatus: fetchResearchStatus,
      loadPlan: fetchModelPlan,
      loadReport: fetchResearchReport,
      includePlan: true,
    });
    assert.equal(progress.status.status, "waiting_user");
    assert.deepEqual(progress.plan, { kind: "unavailable" });
    assert.deepEqual(calls.map((call) => call.url), [STATUS_URL, PLAN_URL]);
    assert.ok(calls.every((call) => call.method === "GET"));
    assert.ok(calls.every((call) => call.body === undefined || call.body === null));
  });
});

test("strict parsing rejects malformed v2 consent and identity fields", async () => {
  for (const mutate of [
    (value: Json) => { value.snapshot.plan.model_consent.data_categories = ["job_description"]; },
    (value: Json) => { value.snapshot.plan.model_consent.authorization.account_id = "not-an-account"; },
    (value: Json) => { value.digest = "not-a-digest"; },
    (value: Json) => { value.status = value.task_status; delete value.task_status; },
  ]) {
    const malformed = v2Plan();
    mutate(malformed);
    globalThis.fetch = async () => Response.json(malformed);
    try {
      await assert.rejects(fetchModelPlan(TASK_ID), /Invalid response/);
    } finally {
      globalThis.fetch = originalFetch;
    }
  }
});

test("the plan deadline limit follows the backend 600 second contract", async () => {
  const accepted = v2Plan();
  accepted.snapshot.plan.model_consent.limits.network_deadline_seconds = 600;
  globalThis.fetch = async () => Response.json(accepted);
  try {
    const plan = await fetchModelPlan(TASK_ID);
    assert.equal(plan.snapshot.plan.model_consent.limits.network_deadline_seconds, 600);
  } finally {
    globalThis.fetch = originalFetch;
  }

  const rejected = v2Plan();
  rejected.snapshot.plan.model_consent.limits.network_deadline_seconds = 601;
  globalThis.fetch = async () => Response.json(rejected);
  try {
    await assert.rejects(fetchModelPlan(TASK_ID), /Invalid response/);
  } finally {
    globalThis.fetch = originalFetch;
  }
});


test("BYOK review uses only the bound provider, host and model and identifies an obsolete binding", async () => {
  const plan = v5BatchesPlan();
  Object.assign(plan.snapshot.plan.model_consent.processing, {
    provider: "custom", model: "byok-openai-compatible", endpoint_id: "byok-openai-compatible-chat-completions",
  });
  plan.byok_target = { provider: "openai", model: "user-model", host: "api.example.com", ignored: "never-render" };
  await withRoutes({ [PLAN_URL]: { body: plan } }, async () => {
    const parsed = await fetchModelPlan(TASK_ID);
    assert.deepEqual(parsed.byok_target, { provider: "openai", model: "user-model", host: "api.example.com" });
    const markup = renderToStaticMarkup(createElement(ModelPlanView, { plan: parsed }));
    for (const value of ["openai", "user-model", "api.example.com", "Token 上限", "平台折算额度"]) assert.ok(markup.includes(value));
    assert.doesNotMatch(markup, /never-render|byok-openai-compatible/);
    plan.byok_target = null;
    const changed = await fetchModelPlan(TASK_ID);
    assert.equal(changed.byok_target, null);
    assert.match(renderToStaticMarkup(createElement(ModelPlanView, { plan: changed })), /需重新核对/);
  });
});
