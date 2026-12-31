import assert from "node:assert/strict";
import { test } from "node:test";
import { API_CREDENTIALS } from "./api-credentials.ts";
import { fetchSources } from "./sources-api.ts";

const id = "00000000-0000-4000-8000-000000000001";
const page = {
  items: [{ id, display_name: "README.md", kind: "repository", url: "https://github.com/acme/app",
    access_scope: "workspace", status: "active", updated_at: "2026-11-22T08:00:00Z",
    active_version: { id, index_status: "ready", fetched_at: "2026-11-22T08:00:00Z", published_at: null, commit_sha: null } }],
  total: 1, limit: 25, offset: 0, kinds: [{ kind: "repository", count: 1 }],
};

test("source filters are encoded and API credentials stay same-origin", async () => {
  const original = globalThis.fetch;
  globalThis.fetch = async (input, init) => {
    const url = new URL(String(input));
    assert.equal(url.pathname, "/v1/sources");
    assert.equal(url.searchParams.get("q"), "FastAPI & RAG");
    assert.equal(url.searchParams.get("kind"), "repository");
    assert.equal(url.searchParams.get("access_scope"), "private");
    assert.equal(url.searchParams.get("sort"), "name_asc");
    assert.equal(init?.cache, "no-store");
    assert.equal(init?.credentials, API_CREDENTIALS);
    return Response.json(page);
  };
  try {
    const result = await fetchSources({ query: " FastAPI & RAG ", kind: "repository", accessScope: "private", sort: "name_asc" });
    assert.equal(result.items[0]?.display_name, "README.md");
  } finally { globalThis.fetch = original; }
});

test("source client rejects responses containing malformed item contracts", async () => {
  const original = globalThis.fetch;
  globalThis.fetch = async () => Response.json({ ...page, items: [{ ...page.items[0], status: "deleted" }] });
  try { await assert.rejects(fetchSources(), /资料列表格式无法识别/); }
  finally { globalThis.fetch = original; }
});


test("source client rejects executable or credential-bearing catalog links", async () => {
  const original = globalThis.fetch;
  try {
    for (const url of ["javascript:alert(1)", "https://user:secret@example.invalid/"]) {
      globalThis.fetch = async () => Response.json({ ...page, items: [{ ...page.items[0], url }] });
      await assert.rejects(fetchSources(), /资料列表格式无法识别/);
    }
  } finally { globalThis.fetch = original; }
});
