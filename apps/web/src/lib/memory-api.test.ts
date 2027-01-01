import assert from "node:assert/strict";
import test from "node:test";
import { fetchMemory, saveMemory, correctMemory, invalidateMemory, deleteMemory, selectMemory, fetchMemorySuggestions, acceptMemorySuggestion, dismissMemorySuggestion, fetchMemoryReuse, saveMemoryReuse, memoryContentError, memoryDraftSaveHint, memoryState, memoryStatement, MemoryApiError } from "./memory-api.ts";

const id = "11111111-1111-4111-8111-111111111111";
const now = "2026-11-09T08:00:00Z";
const content = { statement: "Synthetic fact", excerpt: null, evidence_status: "self_reported" as const, confirmed: true as const, expires_at: null };
const saved = { ...content, id, revision: 1, status: "active", provenance_kind: "user_entered", confirmed_at: now, created_at: now, updated_at: now,
  last_used_at: null, last_used_task_id: null };
const original = globalThis.fetch;

test("编辑经历未改动时给出说明，拦下假保存", () => {
  const fact = { statement: "Synthetic fact", excerpt: null, evidence_status: "self_reported" as const };
  assert.equal(memoryDraftSaveHint(fact, fact), "还没有改动，改完再保存。");
  assert.equal(memoryDraftSaveHint(fact, { ...fact, statement: "Synthetic fact " }), "还没有改动，改完再保存。");
  assert.equal(memoryDraftSaveHint(fact, { ...fact, statement: "改过的事实" }), "");
  assert.equal(memoryDraftSaveHint(fact, { ...fact, excerpt: "补一段原文" }), "");
  assert.equal(memoryDraftSaveHint(fact, { ...fact, evidence_status: "insufficient" }), "");
  assert.equal(memoryDraftSaveHint(null, fact), "");
});

test("saved learning facts hide the repeated resume header when displayed", () => {
  assert.equal(memoryStatement({
    statement: "学习经历：软件工程 本科（杭州电子科技大学）。杭州电子科技大学-软件工程 2016.09-2020.06 本科",
    provenance_kind: "profile_learning",
  }), "软件工程 本科（杭州电子科技大学）");
  assert.equal(memoryStatement({
    statement: "学习经历：软件工程 本科（杭州电子科技大学）。杭州电子科技大学-软件工程 2016.09-2020.06 本科。专业前 5%。",
    provenance_kind: "profile_learning",
  }), "软件工程 本科（杭州电子科技大学）。专业前 5%。");
  assert.equal(memoryStatement({
    statement: "工作经历：Java 后端工程师。负责订单服务。",
    provenance_kind: "profile_work",
  }), "工作经历：Java 后端工程师。负责订单服务。");
});

test("memory reuse reads and updates the server preference with its revision", async () => {
  try {
    globalThis.fetch = async (url, init) => {
      assert.equal(String(url), "http://127.0.0.1:8000/v1/memory/reuse");
      if (init?.method === "PUT") {
        assert.deepEqual(JSON.parse(String(init.body)), { enabled: true, expected_revision: 0 });
        return Response.json({ enabled: true, revision: 1 });
      }
      return Response.json({ enabled: false, revision: 0 });
    };
    assert.deepEqual(await fetchMemoryReuse(), { enabled: false, revision: 0 });
    assert.deepEqual(await saveMemoryReuse(true, 0), { enabled: true, revision: 1 });
    globalThis.fetch = async () => Response.json({ enabled: true, revision: 0 });
    await assert.rejects(fetchMemoryReuse(), /Invalid Memory response/);
  } finally { globalThis.fetch = original; }
});

test("dismissal sends only the reviewed revision and expects an empty response", async () => {
  const candidate = { id, source: "profile_work" as const, statement: saved.statement };
  try {
    globalThis.fetch = async (url, init) => {
      assert.equal(String(url), `http://127.0.0.1:8000/v1/memory/suggestions/${id}/dismissal`);
      assert.equal(init?.method, "POST");
      assert.deepEqual(JSON.parse(String(init?.body)), { profile_revision: 2 });
      return new Response(null, { status: 204 });
    };
    await dismissMemorySuggestion(candidate, 2);
    globalThis.fetch = async () => Response.json({});
    await assert.rejects(dismissMemorySuggestion(candidate, 2), /Invalid Memory response/);
    globalThis.fetch = async () => new Response(null, { status: 409 });
    await assert.rejects(dismissMemorySuggestion(candidate, 2), (error) => error instanceof MemoryApiError && error.status === 409);
  } finally { globalThis.fetch = original; }
});

test("suggestions validate candidate identity and confirm only the reviewed revision", async () => {
  const candidate = { id, statement: saved.statement, source: "profile_work" as const };
  try {
    globalThis.fetch = async () => Response.json({ profile_revision: 2, suggestions: [candidate] });
    assert.deepEqual(await fetchMemorySuggestions(), { profile_revision: 2, suggestions: [candidate] });
    globalThis.fetch = async () => Response.json({ profile_revision: 2, suggestions: [candidate, candidate] });
    await assert.rejects(fetchMemorySuggestions(), /Invalid Memory response/);
    globalThis.fetch = async (url, init) => {
      assert.equal(String(url), `http://127.0.0.1:8000/v1/memory/suggestions/${id}/acceptance`);
      assert.equal(init?.method, "POST");
      assert.deepEqual(JSON.parse(String(init?.body)), { profile_revision: 2 });
      return Response.json(saved);
    };
    assert.equal((await acceptMemorySuggestion(candidate, 2)).id, id);
    await assert.rejects(acceptMemorySuggestion({ ...candidate, statement: "Other statement" }, 2), /Invalid Memory response/);
  } finally { globalThis.fetch = original; }
});

test("task suggestions are opt-in and can be reviewed without a profile", async () => {
  const candidate = { id, statement: saved.statement, source: "task_answer" as const,
    task_id: "22222222-2222-4222-8222-222222222222" };
  try {
    globalThis.fetch = async (url) => {
      assert.equal(new URL(String(url)).search, "?include_task_answers=true");
      return Response.json({ profile_revision: 0, suggestions: [candidate] });
    };
    assert.deepEqual(await fetchMemorySuggestions(true), { profile_revision: 0, suggestions: [candidate] });
    for (const bad of [candidate, { ...candidate, task_id: "invalid" }, { ...candidate, source: "profile_work" }]) {
      globalThis.fetch = async () => Response.json({ profile_revision: 0, suggestions: [bad] });
      await assert.rejects(fetchMemorySuggestions(bad !== candidate), /Invalid Memory response/);
    }
    globalThis.fetch = async (url, init) => {
      assert.deepEqual(JSON.parse(String(init?.body)), { profile_revision: 0 });
      return String(url).endsWith("/dismissal") ? new Response(null, { status: 204 }) : Response.json(saved);
    };
    assert.equal((await acceptMemorySuggestion(candidate, 0)).id, id);
    await dismissMemorySuggestion(candidate, 0);
    await assert.rejects(dismissMemorySuggestion({ ...candidate, source: "profile_work" }, 0), /Invalid Memory suggestion/);
  } finally { globalThis.fetch = original; }
});

test("Memory writes retain caller IDs/revisions, omit identity and use bounded uncached requests", async () => {
  const calls: Array<{ url: string; init?: RequestInit }> = [];
  const response = { ...saved, last_used_at: undefined, last_used_task_id: undefined };
  globalThis.fetch = async (url, init) => {
    calls.push({ url: String(url), init });
    const path = String(url);
    if (path.endsWith("/correction")) return Response.json({ ...response, revision: 2 });
    if (path.endsWith("/invalidation")) return Response.json({ ...response, revision: 2, status: "invalidated" });
    return Response.json(response);
  };
  try {
    assert.equal((await saveMemory(id, content)).last_used_at, null);
    await saveMemory(id, content);
    await correctMemory({ id, revision: 1 }, content); await invalidateMemory({ id, revision: 1 });
    assert.equal(calls[0].url, "http://127.0.0.1:8000/v1/memory/facts");
    assert.deepEqual(JSON.parse(String(calls[0].init?.body)), { id, ...content });
    assert.equal(calls[0].init?.body, calls[1].init?.body);
    assert.equal(calls[2].url.endsWith("/correction"), true);
    assert.equal(JSON.parse(String(calls[2].init?.body)).expected_revision, 1);
    assert.equal(calls[3].url.endsWith("/invalidation"), true);
    for (const call of calls) {
      assert.equal(call.init?.cache, "no-store"); assert.equal(call.init?.credentials, "include");
      assert.ok(call.init?.signal instanceof AbortSignal);
      assert.equal(String(call.init?.body).includes("owner_id"), false);
    }
  } finally { globalThis.fetch = original; }
});

test("Memory reads validate provenance, content and states, and delete accepts only scrubbed tombstones", async () => {
  try {
    globalThis.fetch = async () => Response.json({ facts: [saved], page: 0 });
    assert.equal((await fetchMemory()).facts[0].statement, content.statement);
    for (const bad of [{ ...saved, evidence_status: "verified" }, { ...saved, revision: 0 }, { ...saved, expires_at: "bad" }, { ...saved, provenance_kind: "agent_inferred" }]) {
      globalThis.fetch = async () => Response.json({ facts: [bad], page: 0 });
      await assert.rejects(fetchMemory(), /Invalid Memory response/);
    }
    globalThis.fetch = async () => Response.json({ id, revision: 2, status: "deleted" });
    await deleteMemory({ id, revision: 1 });
    globalThis.fetch = async () => Response.json({ id, revision: 2, status: "deleted", statement: "leaked" });
    await assert.rejects(deleteMemory({ id, revision: 1 }), /Invalid Memory response/);
  } finally { globalThis.fetch = original; }
});

test("Memory reads show an actual task use only with its server timestamp and task ID", async () => {
  const used = { ...saved, last_used_at: now, last_used_task_id: "22222222-2222-4222-8222-222222222222" };
  globalThis.fetch = async () => Response.json({ facts: [used], page: 0 });
  try {
    assert.equal((await fetchMemory()).facts[0].last_used_task_id, used.last_used_task_id);
    globalThis.fetch = async () => Response.json({ facts: [{ ...used, last_used_task_id: null }], page: 0 });
    await assert.rejects(fetchMemory(), /Invalid Memory response/);
  } finally { globalThis.fetch = original; }
});

test("selection copies plain ProfileFact only and rejects malformed or over-budget input", async () => {
  let count = 0;
  globalThis.fetch = async () => { count++; return Response.json({ profile: [{ ...content, owner_id: "ignored", id }] }); };
  try {
    assert.deepEqual(await selectMemory([{ id, revision: 1 }]), [{ statement: content.statement, excerpt: null, evidence_status: "self_reported" }]);
    await assert.rejects(selectMemory([]));
    await assert.rejects(selectMemory([{ id, revision: 1 }, { id, revision: 1 }]));
    assert.equal(count, 1);
    globalThis.fetch = async () => Response.json({ profile: [] });
    await assert.rejects(selectMemory([{ id, revision: 1 }]), /Invalid Memory response/);
  } finally { globalThis.fetch = original; }
});

test("Memory unavailable and stale errors stay failures with manual input guidance", async () => {
  try {
    for (const status of [404, 409, 503]) {
      globalThis.fetch = async () => new Response(null, { status });
      await assert.rejects(fetchMemory(), (error: unknown) => error instanceof MemoryApiError && error.status === status);
    }
    globalThis.fetch = async () => { throw new Error("network failure"); };
    await assert.rejects(fetchMemory(), /network failure/);
  } finally { globalThis.fetch = original; }
});

test("experience status distinguishes an expired item, an invalidation and a future expiry", () => {
  const at = Date.parse(now);
  assert.equal(memoryState({ status: "active", expires_at: now }, at), "已过期");
  assert.equal(memoryState({ status: "invalidated", expires_at: now }, at), "已失效");
  assert.equal(memoryState({ status: "active", expires_at: now }, at - 1), "有效");
  assert.match(memoryContentError({ ...content, expires_at: now }, at), /将来/);
  assert.match(memoryContentError({ ...content, excerpt: "复述" }), /原文/);
  assert.equal(memoryContentError({ ...content, statement: "🚀".repeat(500) }), "");
  assert.match(memoryContentError({ ...content, statement: "字".repeat(501) }), /500/);
});

test("experience writes confirm the exact identifier, next revision, content and requested status", async () => {
  try {
    globalThis.fetch = async () => Response.json(saved);
    await assert.rejects(correctMemory({ id, revision: 1 }, content), /Invalid Memory response/);
    await assert.rejects(saveMemory("22222222-2222-4222-8222-222222222222", content), /Invalid Memory response/);
    await assert.rejects(saveMemory(id, { ...content, statement: "其他内容" }), /Invalid Memory response/);
    globalThis.fetch = async () => Response.json({ ...saved, revision: 2 });
    await assert.rejects(invalidateMemory({ id, revision: 1 }), /Invalid Memory response/);
    globalThis.fetch = async () => Response.json({ error: { code: "MEMORY_DUPLICATE_OR_CONFLICT" } }, { status: 409 });
    await assert.rejects(saveMemory(id, content), /相同经历/);
  } finally { globalThis.fetch = original; }
});
