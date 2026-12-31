import assert from "node:assert/strict";
import { test } from "node:test";
import { fetchOperations, fetchOperationsAccess, fetchAccessAudit, OperationsApiError, operationsErrorMessage } from "./operations-api.ts";

const snapshot = {
  schema_version: "cr-operations-v1", scope: "current_workspace", identity_mode: "controlled_local",
  checked_at: "2026-11-16T20:00:00Z", window_hours: 24,
  tasks: { total: 2, counts: { queued: 2 } },
  runs: { active_leases: 0, expired_leases: 0, failed_24h: 0, reconciling: 0, retry_wait: 0 },
  outbox: { pending: 2, claimed: 0, expired_claims: 0, retry_wait: 0, ready: 2, oldest_pending_at: "2026-11-16T19:00:00Z", oldest_pending_wait_seconds: 3600 },
  queues: { "research:research.run": { pending: 2, oldest_wait_seconds: 3600 }, job_discovery: { pending: 0, oldest_wait_seconds: 0 }, learning_refresh: { pending: 0, oldest_wait_seconds: 0 } },
  controls: { cancel_pending: 0, pause_pending: 0, cancel_oldest_wait_seconds: 0, pause_oldest_wait_seconds: 0 },
  reconciling: { count: 0, oldest_age_seconds: 0 },
  model_calls: { succeeded: 0, failed: 0, unknown: 0, in_flight: 0, average_seconds: 0, max_seconds: 0, success_rate: null },
  reports: { eligible: 0, generated: 0, generation_rate: null },
  migration: { current: "0114_dispatcher_bounded_pages", expected: "0114_dispatcher_bounded_pages", consistent: true },
  ingestion: { sources: 1, versions: 1, indexing: 0, failed: 0 },
  services: { api: "ready", database: "ready", redis: "ready", worker_heartbeat: "offline" },
  connections: { recruitment: "not_configured", learning_search: "not_configured" }, access_audit: "not_configured",
};
test("admin access and snapshots are uncached read-only requests without client-selected role", async () => {
  const original = globalThis.fetch; const calls: string[] = [];
  globalThis.fetch = async (input, init) => {
    const url = String(input); calls.push(url);
    assert.equal(init?.cache, "no-store"); assert.equal(init?.credentials, "include");
    assert.equal(init?.method, undefined); assert.equal(init?.body, undefined);
    assert.ok(init?.signal);
    return Response.json(url.endsWith("/access") ? { allowed: false, scope: "current_workspace", identity_mode: "controlled_local" } : snapshot);
  };
  try {
    assert.equal((await fetchOperationsAccess()).allowed, false);
    assert.deepEqual(await fetchOperations(), snapshot);
    assert.deepEqual(calls, ["http://127.0.0.1:8000/v1/admin/access", "http://127.0.0.1:8000/v1/admin/operations"]);
  } finally { globalThis.fetch = original; }
});
test("authenticated deployments can read the same workspace-scoped admin contracts", async () => {
  const original = globalThis.fetch;
  const access = { allowed: true, scope: "current_workspace", identity_mode: "local" };
  const operations = { ...snapshot, identity_mode: "local" };
  const audit = { schema_version: "cr-access-audit-v1", scope: "current_workspace",
    identity_mode: "local", checked_at: snapshot.checked_at, items: [], next_cursor: null };
  try {
    globalThis.fetch = async (input) => {
      const path = new URL(String(input)).pathname;
      return Response.json(path.endsWith("/access") ? access : path.endsWith("/operations") ? operations : audit);
    };
    assert.deepEqual(await fetchOperationsAccess(), access);
    assert.deepEqual(await fetchOperations(), operations);
    assert.deepEqual(await fetchAccessAudit(), audit);
    globalThis.fetch = async () => Response.json({ ...access, identity_mode: "unknown" });
    await assert.rejects(fetchOperationsAccess(), OperationsApiError);
  } finally { globalThis.fetch = original; }
});
test("audit client preserves filters and cursor, rejects forged or malformed decision records", async () => {
  const original = globalThis.fetch;
  const item = { id: "00000000-0000-0000-0000-000000000001", created_at: "2026-11-17T00:00:00Z", action: "operations_view", decision: "allowed", role_at_access: "admin", is_self: true };
  const body = { schema_version: "cr-access-audit-v1", scope: "current_workspace", identity_mode: "controlled_local", checked_at: item.created_at, items: [item], next_cursor: null };
  try {
    globalThis.fetch = async (input, init) => {
      const url = new URL(String(input));
      assert.equal(url.pathname, "/v1/admin/access-audit");
      assert.equal(url.searchParams.get("decision"), "denied");
      assert.equal(url.searchParams.get("action"), "audit_view");
      assert.equal(url.searchParams.get("cursor"), "a+/=");
      assert.equal(init?.cache, "no-store"); assert.ok(init?.signal);
      return Response.json(body);
    };
    assert.deepEqual(await fetchAccessAudit({ decision: "denied", action: "audit_view", cursor: "a+/=" }), body);
    for (const invalid of [null, { ...body, scope: "all_users" }, { ...body, next_cursor: "" },
      { ...body, items: [item, item] }, { ...body, items: [{ ...item, is_self: "yes" }] },
      { ...body, items: [{ ...item, created_at: "yesterday" }] },
      { ...body, items: [{ ...item, role_at_access: "member" }] },
      { ...body, items: [{ ...item, decision: "success" }] }]) {
      globalThis.fetch = async () => Response.json(invalid);
      await assert.rejects(fetchAccessAudit(), OperationsApiError);
    }
    globalThis.fetch = async () => Response.json({ ...snapshot, access_audit: "ready" });
    assert.equal((await fetchOperations()).access_audit, "ready");
  } finally { globalThis.fetch = original; }
});
test("invalid counters, scopes, timestamps and telemetry are rejected instead of showing green health", async () => {
  const original = globalThis.fetch;
  try {
    for (const value of [null, {}, { ...snapshot, scope: "all_users" }, { ...snapshot, checked_at: "yesterday" },
      { ...snapshot, tasks: { total: 3, counts: { queued: 2 } } },
      { ...snapshot, tasks: { total: 2, counts: { invented: 2 } } },
      { ...snapshot, runs: { ...snapshot.runs, expired_leases: -1 } },
      { ...snapshot, outbox: { ...snapshot.outbox, ready: 1 } },
      { ...snapshot, outbox: { ...snapshot.outbox, oldest_pending_at: null } },
      { ...snapshot, outbox: { ...snapshot.outbox, oldest_pending_wait_seconds: -1 } },
      { ...snapshot, queues: { ...snapshot.queues, job_discovery: { pending: 0 } } },
      { ...snapshot, controls: { ...snapshot.controls, pause_pending: 0.5 } },
      { ...snapshot, model_calls: { ...snapshot.model_calls, success_rate: 1.1 } },
      { ...snapshot, reports: { ...snapshot.reports, generation_rate: -0.1 } },
      { ...snapshot, migration: { ...snapshot.migration, consistent: false } },
      { ...snapshot, ingestion: { ...snapshot.ingestion, sources: true } },
      { ...snapshot, services: { ...snapshot.services, worker_heartbeat: "invented" } },
      { ...snapshot, connections: { ...snapshot.connections, learning_search: "ready" } },
      { ...snapshot, services: { ...snapshot.services, redis: "unavailable", worker_heartbeat: "ready" } }]) {
      globalThis.fetch = async () => Response.json(value);
      await assert.rejects(fetchOperations(), OperationsApiError);
    }
    for (const value of [{ allowed: "true" }, { allowed: true, scope: "all_users", identity_mode: "controlled_local" }]) {
      globalThis.fetch = async () => Response.json(value);
      await assert.rejects(fetchOperationsAccess(), OperationsApiError);
    }
  } finally { globalThis.fetch = original; }
});
test("denied, busy and unavailable requests fail closed without echoing raw service errors", async () => {
  const original = globalThis.fetch;
  try {
    for (const status of [403, 404, 429, 503]) {
      globalThis.fetch = async () => new Response("private secret detail", { status });
      await assert.rejects(fetchOperations(), (error: unknown) => {
        assert.ok(error instanceof OperationsApiError); assert.equal(error.status, status);
        assert.ok(!operationsErrorMessage(error).includes("secret")); return true;
      });
    }
  } finally { globalThis.fetch = original; }
});

test("worker presence accepts observed states without equating offline and failed checks", async () => {
  const original = globalThis.fetch;
  try {
    for (const status of ["ready", "offline", "unavailable"]) {
      globalThis.fetch = async () => Response.json({ ...snapshot, services: { ...snapshot.services, worker_heartbeat: status } });
      assert.equal((await fetchOperations()).services.worker_heartbeat, status);
    }
  } finally { globalThis.fetch = original; }
});

test("learning discovery capability is not interpreted as live provider health", async () => {
  const original = globalThis.fetch;
  try {
    for (const capability of ["not_configured", "github_public_repositories"]) {
      globalThis.fetch = async () => Response.json({ ...snapshot, connections: { ...snapshot.connections, learning_search: capability } });
      assert.equal((await fetchOperations()).connections.learning_search, capability);
    }
  } finally { globalThis.fetch = original; }
});

test("recruitment capability is bounded and never interpreted as live health", async () => {
  const original = globalThis.fetch;
  try {
    for (const capability of ["not_configured", "nowcoder_public", "jobicy_public_engineering", "jobicy_and_nowcoder_public"]) {
      globalThis.fetch = async () => Response.json({ ...snapshot, connections: { ...snapshot.connections, recruitment: capability } });
      assert.equal((await fetchOperations()).connections.recruitment, capability);
    }
    globalThis.fetch = async () => Response.json({ ...snapshot, connections: { ...snapshot.connections, recruitment: "ready" } });
    await assert.rejects(fetchOperations());
  } finally { globalThis.fetch = original; }
});

test("unauthenticated operations requests explain how to regain access", () => {
  assert.equal(
    operationsErrorMessage(new OperationsApiError(401)),
    "请登录后访问管理员控制台。",
  );
});
