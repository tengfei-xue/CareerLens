import assert from "node:assert/strict";
import { test } from "node:test";
import { personalExportErrorMessage, PersonalExportApiError, requestPersonalExport } from "./privacy-api.ts";

const snapshot = {
  schema_version: "cr-personal-export-v1", snapshot_at: "2026-11-17T03:00:00+08:00",
  scope: "current_user_in_current_workspace", sections: { tasks: [] }, section_counts: { tasks: 0 },
};

test("personal export uses a bounded explicit POST without client identity or browser caching", async () => {
  const original = globalThis.fetch;
  let calls = 0;
  globalThis.fetch = async (url, init) => {
    ++calls;
    assert.equal(url, "http://127.0.0.1:8000/v1/privacy/export");
    assert.equal(init?.method, "POST"); assert.equal(init?.cache, "no-store");
    assert.equal(init?.credentials, "include"); assert.equal(init?.body, undefined);
    assert.ok(init?.signal instanceof AbortSignal);
    return Response.json(snapshot);
  };
  try {
    const file = await requestPersonalExport(new AbortController().signal);
    assert.equal(file.filename, "cr-personal-data.json");
    assert.deepEqual(JSON.parse(await file.blob.text()), snapshot);
    assert.equal(calls, 1);
  } finally { globalThis.fetch = original; }
});

test("malformed, truncated and mismatched exports are rejected before downloading", async () => {
  const original = globalThis.fetch;
  try {
    for (const bad of [null, [], {}, { ...snapshot, schema_version: "other" },
      { ...snapshot, scope: "workspace_dump" }, { ...snapshot, snapshot_at: "yesterday" },
      { ...snapshot, sections: {} }, { ...snapshot, section_counts: {} },
      { ...snapshot, section_counts: { tasks: 1 } },
      { ...snapshot, sections: { tasks: "invalid" } }]) {
      globalThis.fetch = async () => Response.json(bad);
      await assert.rejects(requestPersonalExport(), (e: unknown) => e instanceof PersonalExportApiError && e.code === "INVALID_EXPORT");
    }
    for (const response of [new Response("<html>error</html>"), new Response('{"schema_version":', { headers: { "content-type": "application/json" } }),
      new Response(" ".repeat(16 * 1024 * 1024 + 1), { headers: { "content-type": "application/json" } })]) {
      globalThis.fetch = async () => response;
      await assert.rejects(requestPersonalExport());
    }
  } finally { globalThis.fetch = original; }
});

test("service errors stay actionable without displaying raw private server text or retrying automatically", async () => {
  const original = globalThis.fetch;
  try {
    for (const [status, code, expected] of [
      [403, "ACCESS_DENIED", "访问未获允许"], [404, "HTTP_ERROR", "尚未启用"],
      [413, "PERSONAL_EXPORT_TOO_LARGE", "超出"], [429, "PERSONAL_EXPORT_BUSY", "正在生成"],
      [503, "PERSONAL_EXPORT_TIMEOUT", "超时"], [503, "PERSONAL_EXPORT_UNAVAILABLE", "连接"],
    ] as const) {
      let calls = 0;
      globalThis.fetch = async () => { ++calls; return Response.json({ error: { code, message: "private" } }, { status }); };
      await assert.rejects(requestPersonalExport(), (e: unknown) => {
        assert.ok(e instanceof PersonalExportApiError);
        assert.ok(personalExportErrorMessage(e).includes(expected));
        assert.ok(!personalExportErrorMessage(e).includes("private"));
        return true;
      });
      assert.equal(calls, 1);
    }
    assert.ok(!personalExportErrorMessage(new Error("private")).includes("private"));
  } finally { globalThis.fetch = original; }
});
