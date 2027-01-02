import assert from "node:assert/strict";
import { test } from "node:test";
import { deletionObstacles, PersonalDeletionApiError, personalDeletionErrorMessage, personalDeletionSubmissionErrorMessage, requestDeletionPreview, requestPersonalDeletion } from "./personal-deletion-api.ts";

const keys = ["profile_versions", "role_versions", "role_progress", "interview_reviews", "preparation_drafts", "saved_resources",
  "role_requirement_decisions", "learning_results", "saved_resource_file_blobs",
  "job_postings", "job_discovery_runs", "active_job_discovery_runs",
  "preferences", "preparation_schedules", "tasks", "task_answers", "runs", "reports", "task_events",
  "checkpoints", "model_runs", "active_tasks", "active_model_requests",
  "unresolved_model_usage", "linked_source_versions", "research_outbox_events", "tool_operations",
  "model_run_consents", "model_run_evidence_seals", "model_report_publications",
  "checkpoint_blobs", "checkpoint_writes", "tool_operation_evidence", "tool_attempts",
  "approvals", "usage_ledger", "memories", "live_run_leases", "live_outbox_claims",
  "model_budget_accounts", "model_run_evidence_seal_items", "claims", "citations"];
const preview = {
  schema_version: "cr-personal-deletion-preview-v1", scope: "current_user_in_current_workspace", scope_binding: "a".repeat(64),
  snapshot_at: "2026-11-17T07:00:00+00:00", counts: Object.fromEntries(keys.map((key) => [key, 0])),
  blockers: [] as string[], memory_availability: "not_installed",
  excluded_data: ["shared_source_files_and_indexes", "other_members_data",
    "browser_only_records_and_downloaded_exports", "external_provider_records_and_backups"],
};

test("history ignores account-only blockers while both operations require settled usage", async () => {
  const original = globalThis.fetch;
  globalThis.fetch = async () => Response.json({ ...preview,
    counts: { ...preview.counts, linked_source_versions: 2, active_job_discovery_runs: 1 },
    blockers: ["linked_sources_require_ownership_review", "background_work_must_finish"],
  });
  try {
    const { counts } = await requestDeletionPreview();
    assert.deepEqual(deletionObstacles(counts, "history"), []);
    assert.equal(deletionObstacles(counts, "account").length, 2);
    counts.unresolved_model_usage = 3;
    for (const scope of ["history", "account"] as const) {
      assert.match(deletionObstacles(counts, scope).join(""), /3 笔模型用量/);
    }
  } finally { globalThis.fetch = original; }
});

test("deletion preview is an explicit bounded uncached request without client identity", async () => {
  const original = globalThis.fetch;
  let calls = 0;
  globalThis.fetch = async (url, init) => {
    ++calls;
    assert.equal(url, "http://127.0.0.1:8000/v1/privacy/deletion/preview");
    assert.equal(init?.method, "POST"); assert.equal(init?.cache, "no-store");
    assert.equal(init?.credentials, "include"); assert.equal(init?.body, undefined);
    assert.ok(init?.signal instanceof AbortSignal);
    return Response.json(preview);
  };
  try { assert.deepEqual(await requestDeletionPreview(), preview); assert.equal(calls, 1); }
  finally { globalThis.fetch = original; }
});

test("invalid counts, scope, exclusions and contradictory blockers never imply safe deletion", async () => {
  const original = globalThis.fetch;
  const invalid = (cause: unknown) => cause instanceof PersonalDeletionApiError && cause.code === "INVALID_PREVIEW";
  try {
    for (const data of [null, [], {}, { ...preview, scope: "workspace" },
      { ...preview, schema_version: "v2" }, { ...preview, snapshot_at: "invalid" },
      { ...preview, counts: {} }, { ...preview, counts: { ...preview.counts, tasks: -1 } },
      { ...preview, counts: { ...preview.counts, tasks: 1.5 } },
      { ...preview, counts: { ...preview.counts, tasks: Number.MAX_SAFE_INTEGER + 1 } },
      { ...preview, counts: { ...preview.counts, tasks: "1" } },
      { ...preview, counts: { ...preview.counts, task_answers: undefined } },
      { ...preview, counts: { ...preview.counts, task_answers: -1 } },
      { ...preview, excluded_data: [] }, { ...preview, blockers: ["unknown"] },
      { ...preview, blockers: ["tasks_must_stop"] },
      { ...preview, counts: { ...preview.counts, active_tasks: 1 } },
      { ...preview, counts: { ...preview.counts, live_run_leases: 1 } },
      { ...preview, counts: { ...preview.counts, live_outbox_claims: 1 } },
      { ...preview, counts: { ...preview.counts, active_job_discovery_runs: 1 } },
      { ...preview, blockers: ["background_work_must_finish"] },
      { ...preview, counts: { ...preview.counts, memories: 1 } },
      { ...preview, memory_availability: "unknown" }]) {
      globalThis.fetch = async () => Response.json(data);
      await assert.rejects(requestDeletionPreview(), invalid);
    }
    for (const response of [new Response("<html>bad</html>"),
      new Response("{", { headers: { "content-type": "application/json" } }),
      new Response(" ".repeat(32769), { headers: { "content-type": "application/json" } })]) {
      globalThis.fetch = async () => response;
      await assert.rejects(requestDeletionPreview(), invalid);
    }
  } finally { globalThis.fetch = original; }
});

test("all known blockers and installed memory survive valid preview parsing", async () => {
  const original = globalThis.fetch;
  const data = { ...preview, memory_availability: "installed", counts: { ...preview.counts,
    active_tasks: 2, active_model_requests: 1, unresolved_model_usage: 3, linked_source_versions: 1, memories: 5, live_run_leases: 1, live_outbox_claims: 2, active_job_discovery_runs: 1 },
  blockers: ["tasks_must_stop", "model_request_in_flight", "model_usage_requires_reconciliation", "linked_sources_require_ownership_review", "background_work_must_finish"] };
  globalThis.fetch = async () => Response.json(data);
  try { assert.deepEqual(await requestDeletionPreview(), data); }
  finally { globalThis.fetch = original; }
});

test("an active job discovery run alone raises the background work blocker", async () => {
  const original = globalThis.fetch;
  const data = { ...preview, memory_availability: "installed", counts: { ...preview.counts,
    memories: 2, job_discovery_runs: 3, active_job_discovery_runs: 1 },
  blockers: ["background_work_must_finish"] };
  globalThis.fetch = async () => Response.json(data);
  try { assert.deepEqual(await requestDeletionPreview(), data); }
  finally { globalThis.fetch = original; }
});

test("failure is sanitized and never retried or described as deletion completion", async () => {
  const original = globalThis.fetch;
  try {
    for (const [status, code, expected] of [[403, "ACCESS_DENIED", "未获允许"],
      [404, "HTTP_ERROR", "尚未启用"], [429, "PERSONAL_DELETION_PREVIEW_BUSY", "正在处理"],
      [503, "PERSONAL_DELETION_PREVIEW_TIMEOUT", "超时"], [503, "OTHER", "连接"]] as const) {
      let calls = 0;
      globalThis.fetch = async () => { ++calls; return Response.json({ error: { code, message: "private-secret" } }, { status }); };
      await assert.rejects(requestDeletionPreview(), (cause: unknown) => {
        assert.ok(personalDeletionErrorMessage(cause).includes(expected));
        assert.ok(!personalDeletionErrorMessage(cause).includes("private-secret"));
        return true;
      });
      assert.equal(calls, 1);
    }
  } finally { globalThis.fetch = original; }
});

const requestId = "00000000-0000-4000-8000-000000000001";
const receipt = { request_id: requestId, state: "completed", requested_at: "2026-11-17T07:00:00+00:00", completed_at: "2026-11-17T07:00:01+00:00" };

test("deletion sends only the original request identifier and validates its completion receipt", async () => {
  const original = globalThis.fetch;
  let calls = 0;
  globalThis.fetch = async (url, init) => {
    ++calls;
    assert.equal(url, "http://127.0.0.1:8000/v1/privacy/deletion");
    assert.equal(init?.method, "POST"); assert.equal(init?.cache, "no-store");
    assert.equal(init?.credentials, "include"); assert.ok(init?.signal instanceof AbortSignal);
    assert.deepEqual(JSON.parse(String(init?.body)), { request_id: requestId, scope_binding: preview.scope_binding });
    return Response.json(receipt);
  };
  try {
    assert.deepEqual(await requestPersonalDeletion(requestId, preview.scope_binding), receipt);
    assert.deepEqual(await requestPersonalDeletion(requestId, preview.scope_binding), receipt);
    assert.equal(calls, 2);
    await assert.rejects(requestPersonalDeletion("invalid", preview.scope_binding)); assert.equal(calls, 2);
  } finally { globalThis.fetch = original; }
});

test("invalid deletion receipts never claim completion", async () => {
  const original = globalThis.fetch;
  try {
    for (const value of [null, {}, { ...receipt, request_id: "another-request" },
      { ...receipt, state: "started" }, { ...receipt, completed_at: "invalid" },
      { ...receipt, requested_at: "2026-11-17T07:00:00" },
      { ...receipt, completed_at: "2026-11-16T07:00:00+00:00" }]) {
      globalThis.fetch = async () => Response.json(value);
      await assert.rejects(requestPersonalDeletion(requestId, preview.scope_binding), (cause: unknown) => cause instanceof PersonalDeletionApiError && cause.code === "INVALID_RECEIPT");
    }
    for (const response of [new Response("<html>bad</html>"),
      new Response("{", { headers: { "content-type": "application/json" } }),
      new Response(" ".repeat(32769), { headers: { "content-type": "application/json" } })]) {
      globalThis.fetch = async () => response;
      await assert.rejects(requestPersonalDeletion(requestId, preview.scope_binding));
    }
  } finally { globalThis.fetch = original; }
});

test("uncertain deletion responses retain uncertainty and never retry automatically", async () => {
  const original = globalThis.fetch;
  try {
    for (const status of [409, 429, 503]) {
      let calls = 0;
      globalThis.fetch = async () => { ++calls; return Response.json({ error: { code: "UNKNOWN", message: "private-secret" } }, { status }); };
      await assert.rejects(requestPersonalDeletion(requestId, preview.scope_binding), (cause: unknown) => {
        const message = personalDeletionSubmissionErrorMessage(cause);
        assert.ok(!message.includes("private-secret")); assert.ok(!message.includes("未提交"));
        assert.ok(!message.includes("已删除"));
        return true;
      });
      assert.equal(calls, 1);
    }
    globalThis.fetch = async () => { throw new TypeError("private network detail"); };
    await assert.rejects(requestPersonalDeletion(requestId, preview.scope_binding), (cause: unknown) => {
      assert.match(personalDeletionSubmissionErrorMessage(cause), /原请求/);
      assert.doesNotMatch(personalDeletionSubmissionErrorMessage(cause), /未提交|private/);
      return true;
    });
    assert.match(personalDeletionSubmissionErrorMessage(new PersonalDeletionApiError(409, "TASKS_MUST_STOP")), /先结束任务/);
  } finally { globalThis.fetch = original; }
});
