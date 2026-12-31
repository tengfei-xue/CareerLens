import assert from "node:assert/strict";
import test from "node:test";
import { API_CREDENTIALS, API_ORIGIN } from "./api-credentials.ts";
import { ApiError, fetchCitationSource } from "./research-api.ts";

const task = "11111111-1111-4111-8111-111111111111";
const chunk = "22222222-2222-4222-8222-222222222222";

test("saved citation source uses the authorized API and returns plain text", async () => {
  const original = globalThis.fetch;
  const markdown = "# 原文\n\n<script>作为文本显示</script>";
  try {
    globalThis.fetch = async (url, init) => {
      assert.equal(String(url), `${API_ORIGIN}/v1/research-tasks/${task}/citations/${chunk}/source`);
      assert.equal(init?.credentials, API_CREDENTIALS);
      assert.equal(init?.cache, "no-store");
      assert.ok(init?.signal);
      return new Response(markdown, { headers: { "Content-Type": "text/plain" } });
    };
    assert.deepEqual(await fetchCitationSource(task, chunk), { text: markdown });
    await assert.rejects(fetchCitationSource("invalid", chunk));
  } finally {
    globalThis.fetch = original;
  }
});

test("saved citation source preserves authorization errors", async () => {
  const original = globalThis.fetch;
  try {
    globalThis.fetch = async () => new Response("", { status: 404 });
    await assert.rejects(
      fetchCitationSource(task, chunk),
      (error: unknown) => error instanceof ApiError && error.status === 404,
    );
  } finally {
    globalThis.fetch = original;
  }
});
