import assert from "node:assert/strict";
import test from "node:test";
import { API_CREDENTIALS, API_ORIGIN } from "./api-credentials.ts";
import { DiagnosticApiError, fetchDiagnosticSessions, transitionDiagnostic } from "./diagnostic-api.ts";

test("diagnostic list validates records and requests the selected page", async () => {
  const original = globalThis.fetch;
  try {
    globalThis.fetch = async (url, init) => {
      assert.equal(String(url), `${API_ORIGIN}/v1/diagnostics?limit=50&offset=50`);
      assert.equal(init?.credentials, API_CREDENTIALS);
      return Response.json({
        items: [{
          session_id: "session-1",
          title: "后端工程师",
          company: "示例公司",
          location: "上海",
          state: "draft",
          updated_at: "2026-01-01T00:00:00Z",
        }],
        has_more: false,
      });
    };
    const listed = await fetchDiagnosticSessions(50);
    assert.equal(listed.items[0].state, "draft");
    assert.equal(listed.items[0].company, "示例公司");
    assert.equal(listed.items[0].location, "上海");

    globalThis.fetch = async () => Response.json({
      items: [{
        session_id: "session-1",
        title: "后端工程师",
        company: null,
        location: null,
        state: "unknown",
        updated_at: "invalid",
      }],
      has_more: false,
    });
    await assert.rejects(fetchDiagnosticSessions());
  } finally {
    globalThis.fetch = original;
  }
});

test("diagnostic transitions use configured API and read the persisted state", async () => {
  const original = globalThis.fetch;
  const calls: Array<{ url: string; init?: RequestInit }> = [];
  globalThis.fetch = async (url, init) => {
    calls.push({ url: String(url), init });
    return Response.json(init?.method === "POST" ? { state: "confirmed" } : {
      session_id: "session-1",
      state: "confirmed",
      revision: 1,
      review_digest: "digest",
      snapshot: { snapshot_digest: "snapshot", request: { job: { title: "后端工程师", text: "Python" }, facts: [] } },
      review: { requirements: [], extraction_outcome: "complete" },
    });
  };
  try {
    assert.equal((await transitionDiagnostic("session-1", "confirmed", "digest")).state, "confirmed");
    assert.deepEqual(calls.map((call) => call.url), [
      `${API_ORIGIN}/v1/diagnostics/session-1/confirmed`,
      `${API_ORIGIN}/v1/diagnostics/session-1`,
    ]);
    assert.deepEqual(JSON.parse(String(calls[0].init?.body)), { expected_digest: "digest" });
    assert.ok(calls.every((call) => call.init?.cache === "no-store"));
    assert.ok(calls.every((call) => call.init?.credentials === API_CREDENTIALS));

    globalThis.fetch = async () => Response.json({ error: { code: "REVIEW_VERSION_CONFLICT" } }, { status: 409 });
    await assert.rejects(
      transitionDiagnostic("session-1", "execute", "stale"),
      (error: unknown) => error instanceof DiagnosticApiError && error.status === 409,
    );
  } finally {
    globalThis.fetch = original;
  }
});
