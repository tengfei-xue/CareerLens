import assert from "node:assert/strict";
import { test } from "node:test";
import {
  discoverLearningResources, fetchAutomaticLearningResources, fetchLearningContext, fetchLearningPreview,
  canPublishSavedLink, publicationError, publishSavedResource, refreshLearningResources,
  learningErrorMessage, learningResultsMatchContext, latestLearningResults, LearningApiError,
  setLearningResourceDismissed,
  type LearningContext,
} from "./learning-resources-api.ts";
const id = "00000000-0000-4000-8000-000000000001";
const context: Omit<LearningContext, "topics" | "recent_results"> = {
  provider: "github-public-repositories", role_id: id, role_revision: 1, profile_revision: 2,
};
const results = { ...context, topic: "FastAPI", checked_at: "2026-11-17T00:00:00Z", incomplete: false, items: [{
  title: "example/guide", url: "https://github.com/example/guide", description: "Example", language: "Python", updated_at: "2026-11-17T00:00:00Z", saved: true,
}] };
test("learning search sends only role id and technical topic with bounded uncached requests", async () => {
  const original = globalThis.fetch;
  globalThis.fetch = async (input, init) => {
    assert.equal(init?.cache, "no-store"); assert.equal(init?.credentials, "include"); assert.ok(init?.signal);
    if (String(input).includes("/context/")) return Response.json({ ...context, topics: ["FastAPI"] });
    assert.equal(init?.method, "POST"); assert.deepEqual(JSON.parse(init?.body as string), { role_id: id, topic: "FastAPI" });
    return Response.json(results);
  };
  try { assert.deepEqual((await fetchLearningContext(id)).topics, ["FastAPI"]); assert.deepEqual(await discoverLearningResources(id, "FastAPI"), results); }
  finally { globalThis.fetch = original; }
});
test("learning context restores recent results bound to its current role and profile revisions", async () => {
  const original = globalThis.fetch;
  globalThis.fetch = async () => Response.json({
    ...context,
    topics: ["FastAPI"],
    recent_results: [{ ...results, role_id: id }],
  });
  try {
    const value = await fetchLearningContext(id);
    assert.equal(value.recent_results.length, 1);
    assert.deepEqual(value.recent_results[0], { ...results, role_id: id });
  } finally { globalThis.fetch = original; }
});
test("README preview uses only a bounded role-topic-repository request", async () => {
  const original = globalThis.fetch;
  const requests: Request[] = [];
  globalThis.fetch = async (input, init) => {
    requests.push(new Request(input, init));
    return Response.json({
      repository: "example/guide",
      blob_sha: "a".repeat(40),
      markdown: "# Title\n\n" + "Complete README\n".repeat(200),
      content_kind: "original_readme",
      source_url: "https://github.com/example/guide/blob/main/README.md",
    });
  };
  try {
    assert.deepEqual(
      await fetchLearningPreview(id, "FastAPI", "example/guide", new AbortController().signal),
      {
        markdown: "# Title\n\n" + "Complete README\n".repeat(200),
        sourceUrl: "https://github.com/example/guide/blob/main/README.md",
        contentKind: "original_readme",
      },
    );
    assert.equal(requests[0]!.url, "http://127.0.0.1:8000/v1/learning-resources/preview");
    assert.equal(requests[0]!.method, "POST");
    assert.equal(requests[0]!.cache, "no-store");
    assert.equal(requests[0]!.credentials, "include");
    assert.deepEqual(await requests[0]!.json(), {
      role_id: id, topic: "FastAPI", repository: "example/guide",
    });
    await assert.rejects(
      fetchLearningPreview(id, "FastAPI", "example/private?token=x", new AbortController().signal),
    );
    assert.equal(requests.length, 1);
  } finally { globalThis.fetch = original; }
});

test("refresh invokes the real public-resource search endpoint", async () => {
  const original = globalThis.fetch;
  const requests: Request[] = [];
  globalThis.fetch = async (input, init) => {
    requests.push(new Request(input, init));
    return Response.json({ status: "ready", result: { ...results, page: 2, page_size: 8, total: 9, total_pages: 2 }, new_count: 1 });
  };
  try {
    const response = await refreshLearningResources(undefined, 2);
    assert.equal(requests[0]?.method, "POST");
    assert.equal(requests[0]?.url, "http://127.0.0.1:8000/v1/learning-resources/refresh?page=2&page_size=8");
    assert.equal(response.result?.pagination?.page, 2);
  } finally { globalThis.fetch = original; }
});
test("learning results reject dangerous URLs, switched contexts and malformed metadata", async () => {
  const original = globalThis.fetch;
  try {
    for (const body of [{ ...results, role_id: "other" }, { ...results, topic: "Redis" }, { ...results, incomplete: "false" },
      { ...results, items: [{ ...results.items[0], url: "javascript:alert(1)" }] }, { ...results, items: [results.items[0], results.items[0]] },
      { ...results, items: [{ ...results.items[0], saved: "yes" }] }]) {
      globalThis.fetch = async () => Response.json(body); await assert.rejects(discoverLearningResources(id, "FastAPI"));
    }
    globalThis.fetch = async () => Response.json({ ...context, topics: ["FastAPI", "FastAPI"] });
    await assert.rejects(fetchLearningContext(id));
    globalThis.fetch = async () => { throw new Error("network should not run"); };
    await assert.rejects(fetchLearningContext("invalid"), /岗位编号/);
  } finally { globalThis.fetch = original; }
});
test("learning failures retain status without echoing upstream payload", async () => {
  const original = globalThis.fetch;
  try {
    for (const status of [404,409,422,429,503]) {
      globalThis.fetch = async () => new Response("secret upstream", { status });
      await assert.rejects(discoverLearningResources(id, "FastAPI"), (cause: unknown) => {
        assert.ok(cause instanceof LearningApiError); assert.equal(cause.status, status); assert.ok(!learningErrorMessage(cause).includes("secret")); return true;
      });
    }
  } finally { globalThis.fetch = original; }
});
test("learning dismissals send the exact repository url and boolean and accept only a bodyless 204", async () => {
  const original = globalThis.fetch;
  const requests: Request[] = [];
  globalThis.fetch = async (input, init) => {
    requests.push(new Request(input, init));
    return new Response(null, { status: 204 });
  };
  try {
    const url = "https://github.com/example/guide";
    await setLearningResourceDismissed(url, true);
    await setLearningResourceDismissed(url, false);
    assert.equal(requests.length, 2);
    assert.deepEqual(requests.map((request) => ({
      url: request.url,
      method: request.method,
      cache: request.cache,
      credentials: request.credentials,
      contentType: request.headers.get("content-type"),
    })), [true, false].map(() => ({
      url: "http://127.0.0.1:8000/v1/learning-resources/dismissals",
      method: "POST",
      cache: "no-store",
      credentials: "include",
      contentType: "application/json",
    })));
    assert.deepEqual(await Promise.all(requests.map((request) => request.json())), [
      { url, dismissed: true },
      { url, dismissed: false },
    ]);
  } finally {
    globalThis.fetch = original;
  }
});
test("learning dismissals reject invalid urls and any response other than 204", async () => {
  const original = globalThis.fetch;
  try {
    let called = false;
    globalThis.fetch = async () => { called = true; return new Response(null, { status: 204 }); };
    await assert.rejects(setLearningResourceDismissed("https://github.com/example/guide?token=secret", true), /资料链接/);
    assert.equal(called, false);
    for (const status of [200, 409, 422, 503]) {
      globalThis.fetch = async () => new Response(null, { status });
      await assert.rejects(setLearningResourceDismissed("https://github.com/example/guide", true), (cause: unknown) => {
        assert.ok(cause instanceof LearningApiError);
        assert.equal(cause.status, status);
        return true;
      });
    }
  } finally {
    globalThis.fetch = original;
  }
});
test("automatic learning results are strict, uncached and scoped to the selected context", async () => {
  const original = globalThis.fetch;
  const calls: Request[] = [];
  globalThis.fetch = async (url, init) => {
    const request = new Request(url, init);
    calls.push(request);
    return Response.json({ status: "ready", result: results, new_count: 2 });
  };
  try {
    const automatic = await fetchAutomaticLearningResources();
    assert.equal(calls[0]!.url, "http://127.0.0.1:8000/v1/learning-resources/automatic");
    assert.equal(calls[0]!.cache, "no-store");
    assert.equal(calls[0]!.credentials, "include");
    assert.equal(calls[0]!.method, "GET");
    assert.deepEqual(automatic, { status: "ready", result: results, new_count: 2 });
    const selectedContext: LearningContext = { ...context, topics: ["FastAPI"], recent_results: [] };
    assert.equal(learningResultsMatchContext(automatic.result, selectedContext, "FastAPI"), true);
    assert.equal(learningResultsMatchContext(automatic.result, { ...selectedContext, role_revision: 2 }, "FastAPI"), false);
    assert.equal(learningResultsMatchContext(automatic.result, { ...selectedContext, profile_revision: 3 }, "FastAPI"), false);
    assert.equal(learningResultsMatchContext(automatic.result, selectedContext, "Redis"), false);
  } finally { globalThis.fetch = original; }

  try {
    for (const body of [
      { status: "disabled", result: results, new_count: 0 },
      { status: "ready", result: null, new_count: 0 },
      { status: "waiting", result: null, new_count: 1 },
      { status: "ready", new_count: 0 },
      { status: "ready", result: results, new_count: 9 },
      { status: "unknown", result: null, new_count: 0 },
      { status: "ready", result: { ...results, role_id: "invalid" }, new_count: 0 },
    ]) {
      globalThis.fetch = async () => Response.json(body);
      await assert.rejects(fetchAutomaticLearningResources());
    }
    for (const body of [
      { status: "disabled", result: null, new_count: 0 },
      { status: "waiting", result: null, new_count: 0 },
      { status: "unavailable", result: null, new_count: 0 },
      { status: "unavailable", result: results, new_count: 1 },
    ]) {
      globalThis.fetch = async () => Response.json(body);
      assert.deepEqual(await fetchAutomaticLearningResources(), body);
    }
  } finally { globalThis.fetch = original; }
});

test("refresh preserves either individual filter and rejects unrelated results", async () => {
  const original = globalThis.fetch;
  const calls: URLSearchParams[] = [];
  globalThis.fetch = async (input) => {
    calls.push(new URL(String(input)).searchParams);
    return Response.json({ status: "ready", result: results, new_count: 0 });
  };
  try {
    await refreshLearningResources(undefined, 1, id);
    assert.equal(calls[0]!.get("role_id"), id);
    assert.equal(calls[0]!.has("topic"), false);
    await refreshLearningResources(undefined, 1, undefined, "FastAPI");
    assert.equal(calls[1]!.get("topic"), "FastAPI");
    assert.equal(calls[1]!.has("role_id"), false);
    await assert.rejects(refreshLearningResources(undefined, 1, id, "Kafka"), /不一致/);
  } finally { globalThis.fetch = original; }
});

test("discovery separates a personal link from a bound citation version", async () => {
  const original = globalThis.fetch;
  try {
    const item = { ...results.items[0], saved_resource_id: id, source_version_id: null };
    globalThis.fetch = async () => Response.json({ ...results, items: [item] });
    assert.deepEqual((await discoverLearningResources(id, "FastAPI")).items[0], item);
    for (const bad of [{ saved: false }, { saved_resource_id: "invalid" }, { source_version_id: "invalid" }]) {
      globalThis.fetch = async () => Response.json({ ...results, items: [{ ...item, ...bad }] });
      await assert.rejects(discoverLearningResources(id, "FastAPI"), /版本不一致/);
    }
  } finally { globalThis.fetch = original; }
});

test("only a published receipt for the current bookmark enables citation", async () => {
  const original = globalThis.fetch;
  const url = "https://github.com/example/guide";
  const saved = { id, revision: 2, title: "example/guide", url, category: "", note: "", tags: [],
    source_id: "00000000-0000-4000-8000-000000000002", source_version_id: "00000000-0000-4000-8000-000000000003",
    file_name: null, file_content_type: null, file_size: null, file_sha256: null,
    file_deleted_at: null, file_available: false, created_at: results.checked_at, updated_at: results.checked_at };
  try {
    for (const link of [url, url + "/"]) assert.equal(canPublishSavedLink(link), true);
    for (const link of [null, url + "?ref=x", url + "/tree/main", "https://example.invalid/guide", "https://github.com/abc/.."]) {
      assert.equal(canPublishSavedLink(link), false);
    }
    globalThis.fetch = async (input, init) => {
      assert.equal(init?.method, "POST");
      assert.equal(new URL(String(input)).pathname, `/v1/saved-resources/${id}/publish`);
      return Response.json(saved);
    };
    assert.deepEqual(await publishSavedResource(id), saved);
    for (const patch of [{ id: saved.source_id }, { source_id: null, source_version_id: null }]) {
      globalThis.fetch = async () => Response.json({ ...saved, ...patch });
      await assert.rejects(publishSavedResource(id), /版本未保存/);
    }
    assert.match(publicationError(new LearningApiError(404, "LEARNING_README_MISSING")), /README/);
    assert.match(publicationError(new LearningApiError(429)), /稍后/);
  } finally { globalThis.fetch = original; }
});


test("automatic results never replace a newer manual search or a removed topic", () => {
  const selected = { ...context, topics: ["FastAPI"], recent_results: [results] };
  const newer = { ...results, checked_at: "2027-01-01T12:00:01Z", items: [] };
  assert.deepEqual(latestLearningResults(selected, newer), [newer]);
  assert.deepEqual(latestLearningResults({ ...selected, recent_results: [newer] }, results), [newer]);
  assert.deepEqual(latestLearningResults(selected, { ...newer, topic: "Redis" }), [results]);
  assert.deepEqual(latestLearningResults(selected, { ...newer, role_revision: 2 }), [results]);
});
